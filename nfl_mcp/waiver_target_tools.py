"""Who to claim off waivers this week, for one specific roster.

The weekly cycle is lineup / waivers / trades. ``get_weekly_briefing`` answers
the lineup question and ``analyze_trade`` the trade question; the waiver question
had no tool. What existed answers something adjacent: ``get_trending_players`` is
league-agnostic (it reports what *everyone* is adding, including players already
rostered in your league), ``recommend_faab_bid`` needs you to already know the
name, and ``get_waiver_wire_dashboard`` reads the transaction log rather than the
pool.

This starts from the pool: every athlete nobody in the league rosters, projected
for the coming week in the league's own scoring, and scored by the only thing
that makes a claim worth making — how much better they are than the player they
would displace in your lineup.

Close calls are ordered by role security (`news_signals.role_security`): a
role that is growing ranks ahead of one propped up by a teammate's absence,
and on the drop side a bench player in a shrinking role (lost share, a
committee, week-to-week) comes up before one in a settled role.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from . import news_signals, ros, status_carryover
from .briefing_tools import _staleness_warnings
from .database import get_shared_db
from .errors import create_success_response
from .game_clock import game_lock, parse_kickoff, week_games
from .injury_match import injury_for_row, misses_this_week
from .lineup_slots import starting_slot_list
from .player_pool import playing_options, unsigned_free_agents
from .player_values import get_values_service
from .roster_needs import (
    lineup_bars,
    lineup_gain,
    lineup_slots,
    slot_counts,
    starting_lineup,
    starting_lineup_total,
)
from .teamless import REASON, as_drop, teamless_rostered
from .teams import normalize_team
from .trade_analyzer_tools import league_format_from_settings
from .waiver_rules import (
    COVER_MEDIUM_GAIN,
    WEEK_HIGH_GAIN,
    horizon_worth,
    latest_drops,
    priority_strategy,
    sits_out_week,
    trend_demand,
    waiver_rules,
    waiver_status,
)

logger = logging.getLogger(__name__)

# A lineup gain this large (well clear of the projection's ~5.8-point MAE
# once summed over a season of such weeks) is worth spending priority on.
_HIGH_WORTH_UPGRADE = 3.0

_LOCK_FIELDS = ("kickoff", "kickoff_local", "kickoff_weekday", "locked", "game_status")


def _now() -> datetime:
    """The clock the lock and waiver timing read; a seam for tests."""
    return datetime.now(UTC)


def _claim_worth(verdict: str, upgrade: float, cover_gain: float | None = None) -> str:
    """How much a target is worth to you, in `priority_strategy`'s terms."""
    if verdict == "upgrade":
        return "high" if upgrade >= _HIGH_WORTH_UPGRADE else "medium"
    if verdict == "cover":
        return "high" if (cover_gain or 0.0) >= WEEK_HIGH_GAIN else "medium"
    return "low"


def _without_locked_starters(
    players: list[dict], slots: dict[str, int], starters: list | None, roster_positions
) -> tuple[list[dict], dict[str, int]]:
    """The part of a lineup that can still change: players whose game has not
    started, and the slots not already held by a locked starter.

    A starter whose game kicked off keeps his seat whatever a waiver add
    projects, and a benched player whose game started cannot come in, so
    neither may set the bar a claim has to clear.
    """
    locked_ids = {str(p.get("player_id")) for p in players if p.get("locked")}
    if not locked_ids:
        return players, slots
    open_slots = dict(slots)
    for pid, slot in zip(starters or [], starting_slot_list(roster_positions), strict=False):
        if str(pid) in locked_ids and open_slots.get(slot, 0) > 0:
            open_slots[slot] -= 1
    return [p for p in players if not p.get("locked")], open_slots


# Positions a claim is ever made for. Kickers and defenses are included because
# streaming them is most of what waiver claims are actually spent on.
CLAIMABLE_POSITIONS = ("QB", "RB", "WR", "TE", "K", "DEF")

# Sleeper roster statuses that mean the player is not an option this week.
_INACTIVE_STATUSES = {"Inactive", "Non Football Injury", "Practice Squad"}

# Below this the "upgrade" is inside the noise of a weekly projection (MAE is
# ~5.8 points), so calling it an upgrade would be false precision.
_MEANINGFUL_UPGRADE = 1.5

# How a drop candidate is ranked: mostly by rest-of-season market value, partly
# by this week's projection. One bad week says little; a low market value says
# the league agrees he is replaceable.
_DROP_VALUE_WEIGHT = 0.6
# With rest-of-season projections (ros.py) they are the main term: the points
# he is expected to score from here on, byes and injury absences included, in
# this league's scoring. Market value and this week keep a smaller say.
_DROP_ROS_WEIGHTS = {"ros": 0.5, "value": 0.3, "week": 0.2}
_MAX_DROP_CANDIDATES = 5
# With this many fantasy weeks left (this one included) or fewer, market value
# no longer speaks for a player: what he adds to the remaining lineups does.
_SHORT_HORIZON_WEEKS = 2
_MAX_STASHES = 5
# Free agents per position whose next week is projected for a stash. Defenses
# are all read: their week turns on the opponent, not on who they are.
_STASH_POOL = {"DEF": 32, "DST": 32, "K": 8, "QB": 6, "RB": 8, "WR": 8, "TE": 6}

# Role security (`news_signals.role_security`, -2..+2: the role read, news
# flags, volume borrowed from an absent teammate). A waiver target's rank
# moves by this many points per unit -- at most 1.5, inside the projection's
# noise, so it orders close calls rather than overriding a real gap; the
# verdict ("upgrade") still rests on the points alone. A drop candidate's
# keep score (0-1, relative to the roster) moves by `_DROP_ROLE_WEIGHT` per
# unit, so a bench player in a shrinking role (a lost target share, a
# committee, week-to-week) surfaces ahead of one in a settled role.
# Heuristic, not backtested yet (news text history: `injury_news_history`,
# `evals/backtest/signal_history.py`).
_ROLE_SECURITY_POINTS = 0.75
_DROP_ROLE_WEIGHT = 0.08

# Roster slots that do not count against the active roster size.
_NON_ROSTER_SLOTS = {"IR", "TAXI"}


def _value_of(player: dict) -> float:
    return float(player.get("value") or 0.0)


def _security(player: dict) -> float:
    return float((player.get("role_security") or {}).get("score") or 0.0)


def _ros_of(player: dict) -> float | None:
    ros = player.get("ros_total")
    return None if ros is None else float(ros)


def _keep_scores(players: list[dict]) -> dict[int, float]:
    """How much each player is worth keeping, 0-1, relative to his own roster."""
    top_value = max((_value_of(p) for p in players), default=0.0) or 1.0
    top_points = max((float(p.get("projected_points") or 0.0) for p in players),
                     default=0.0) or 1.0
    if any(_ros_of(p) is not None for p in players):
        top_ros = max((_ros_of(p) or 0.0 for p in players), default=0.0) or 1.0
        w = _DROP_ROS_WEIGHTS
        return {
            id(p): round(
                w["ros"] * (_ros_of(p) or 0.0) / top_ros
                + w["value"] * _value_of(p) / top_value
                + w["week"] * float(p.get("projected_points") or 0.0) / top_points,
                3,
            )
            for p in players
        }
    return {
        id(p): round(
            _DROP_VALUE_WEIGHT * _value_of(p) / top_value
            + (1 - _DROP_VALUE_WEIGHT) * float(p.get("projected_points") or 0.0) / top_points,
            3,
        )
        for p in players
    }


def _week_points(p: dict, week: int) -> float:
    weekly = p.get("ros_weekly") or {}
    return float(weekly.get(week, weekly.get(str(week), 0.0)) or 0.0)


def _week_total(players: list[dict], slots: dict[str, int], week: int) -> float:
    """Points of the best lineup in ``week``, from the ROS weekly points."""
    from .lineup_slots import expand_slots, optimal_lineup

    def pts(p):
        return _week_points(p, week)
    return sum(pts(p) for p in optimal_lineup(players, expand_slots(slots), value=pts) if p)


def _short_horizon(weeks_left: int | None) -> bool:
    return weeks_left is not None and weeks_left <= _SHORT_HORIZON_WEEKS


def _droppable(players: list[dict], slots: dict[str, int],
               protected_ids: set[str], weeks_left: int | None = None) -> list[dict]:
    """Bench players who could go, least worth keeping first.

    Never anyone who starts in the best lineup or whom the manager has set as
    a starter (``protected_ids``) — the drop list used to be the five lowest
    projections, which put a FLEX starter worth 2249 on it — and never a
    player who projects low only because he misses this week: a zero for an
    Out starter says nothing about the rest of the season.

    In the last `_SHORT_HORIZON_WEEKS` (``weeks_left``) the order is what the
    remaining lineups lose without him, then his remaining points.
    """
    starting = {id(p) for p in starting_lineup(players, slots)}
    keep = _keep_scores(players)
    # A shrinking or borrowed role lowers it, a secure one raises it.
    keep = {id(p): round(keep[id(p)] + _DROP_ROLE_WEIGHT * _security(p), 3) for p in players}
    bench = [
        p for p in players
        if id(p) not in starting
        and str(p.get("player_id")) not in protected_ids
        and not misses_this_week(p.get("injury_status"))
    ]
    if _short_horizon(weeks_left) and any(p.get("ros_weekly") for p in players):
        weeks = sorted({int(w) for p in players for w in p.get("ros_weekly") or {}})
        full = {w: _week_total(players, slots, w) for w in weeks}
        loss = {id(p): round(sum(full[w] - _week_total([o for o in players if o is not p], slots, w)
                                 for w in weeks), 1) for p in bench}
        bench.sort(key=lambda p: (loss[id(p)], _ros_of(p) or 0.0, keep[id(p)]))
        return [{**p, "keep_score": keep[id(p)], "lineup_loss": loss[id(p)]} for p in bench]
    bench.sort(key=lambda p: (keep[id(p)], _value_of(p), p.get("projected_points") or 0.0))
    return [{**p, "keep_score": keep[id(p)]} for p in bench]


def _lineup_net(target: dict, drop: dict, players: list[dict],
                slots: dict[str, int]) -> float | None:
    """Rest-of-season points the best lineup gains by swapping `drop` for
    `target`, week by week from the ROS weekly points (``ros_weekly``); None
    without them. The lineup decides, so a QB2 behind a starter is worth what
    he would start, not his raw ROS total."""
    from .lineup_slots import expand_slots, optimal_lineup
    if not target.get("ros_weekly") or not drop.get("ros_weekly"):
        return None
    slot_list = expand_slots(slots)
    weeks = sorted({int(w) for w in target["ros_weekly"]} | {int(w) for w in drop["ros_weekly"]})
    after = [p for p in players if p is not drop and p.get("player_id") != drop.get("player_id")]
    after.append(target)
    net = 0.0
    for w in weeks:
        def pts(p, w=w):
            weekly = p.get("ros_weekly") or {}
            return float(weekly.get(w, weekly.get(str(w), 0.0)) or 0.0)
        before = sum(pts(p) for p in optimal_lineup(players, slot_list, value=pts) if p)
        later = sum(pts(p) for p in optimal_lineup(after, slot_list, value=pts) if p)
        net += later - before
    return round(net, 1)


def _outvalues(target: dict, drop: dict, players: list[dict] | None = None,
               slots: dict[str, int] | None = None, weeks_left: int | None = None) -> bool:
    """Whether a claim is worth more than the player it would cost.

    Rest-of-season value decides, because a drop is permanent and this week's
    edge is not. The one exception is a player the market does not price at
    all (a kicker, a defense, a deep bench body), who can go for any real
    lineup gain.
    """
    target_ros, drop_ros = _ros_of(target), _ros_of(drop)
    cross = (target.get("position") and drop.get("position")
             and target.get("position") != drop.get("position"))
    if _short_horizon(weeks_left) and players is not None and slots:
        net = _lineup_net(target, drop, players, slots)
        if net is not None:
            # Cover for a starter who may sit is worth its expected points in
            # the weeks he does, which a lineup of projected starters leaves out.
            return net + float((target.get("covers") or {}).get("gain") or 0.0) > 0
    if cross and _value_of(target) > 0 and _value_of(drop) > 0:
        # Raw ROS points do not compare across positions: a backup QB's 135
        # in a one-QB league "beat" a 55-point RB the lineup actually uses.
        # The market value prices the position (and the league's QB format).
        return _value_of(target) > _value_of(drop)
    if cross and players is not None and slots:
        # No market value on one side: what the lineup gains over the rest of
        # the season, not raw ROS points across positions.
        net = _lineup_net(target, drop, players, slots)
        if net is not None:
            return net > 0
    if target_ros is not None and drop_ros is not None:
        # Rest-of-season points, when both are projected, are the direct
        # measure of "worth more from here on" in this league's scoring.
        if target_ros > drop_ros:
            return True
    elif _value_of(target) > _value_of(drop):
        return True
    return _value_of(drop) == 0 and target.get("upgrade_points", 0.0) >= _MEANINGFUL_UPGRADE


def _worth_text(p: dict, points: bool = False) -> str:
    """"value N, P pts, R ROS" — the market value only when there is one: a
    player the market does not price (a kicker, a deep bench body) read as
    "value 0", which looked like a real price."""
    parts = []
    if p.get("value") is not None:
        parts.append(f"value {int(p['value'])}")
    else:
        parts.append("no market value")
    if points:
        parts.append(f"{p.get('projected_points')} pts")
    if _ros_of(p) is not None:
        parts.append(f"{p['ros_total']} ROS")
    return ", ".join(parts)


def _pair_drop(target: dict, players: list[dict], slots: dict[str, int],
               set_starters: set[str], open_spots: int,
               locked_ids: set[str] | None = None,
               teamless: list[dict] | None = None,
               weeks_left: int | None = None,
               needed: set[str] | None = None) -> tuple[dict | None, str]:
    """The player to drop for `target`, or None and why not.

    ``locked_ids`` are players whose game has started: Sleeper does not let
    them be dropped, so they are never offered. ``teamless`` are rostered
    players with no NFL team (`teamless.teamless_rostered`): worth nothing
    and never locked, so they go first. ``needed``: ids of players an earlier
    week's lineup still wants (`_needed_before`), never the drop.
    """
    if open_spots > 0:
        return None, "Open roster spot — no drop needed."
    free = [t for t in teamless or [] if not t.get("in_reserve")]
    if free:
        return as_drop(free[0]), (f"Drop {free[0]['name']} — {REASON}.")
    # Judged on the roster *after* the add: a starter he displaces at his own
    # position (the kicker a streamer replaces) becomes droppable; a set
    # starter elsewhere does not.
    same_position = {
        str(p.get("player_id")) for p in players if p.get("position") == target.get("position")
    }
    handcuffs = _at_risk_handcuffs(players, slots, set_starters)
    protected = (set_starters - same_position) | (locked_ids or set()) | set(handcuffs) \
        | (needed or set())
    for candidate in _droppable([*players, target], slots, protected, weeks_left):
        if candidate.get("player_id") == target.get("player_id"):
            continue
        if _outvalues(target, candidate, players, slots, weeks_left):
            role = candidate.get("role_security") or {}
            why = (f" Role {role['label']}: {role['reasons'][0]}."
                   if role.get("score", 0) < 0 and role.get("reasons") else "")
            return ({k: candidate.get(k) for k in (
                "player_id", "name", "position", "projected_points", "value",
                "ros_total", "role_security", "kickoff", "kickoff_local")},
                f"Drop {candidate['name']} ({_worth_text(candidate, points=True)}) — "
                f"worth less than {target['name']} ({_worth_text(target) or 'more'})." + why)
        break  # the least-valuable bench player is worth more; the rest are too
    if locked_ids:
        # Would a player whose game has started be the drop? Then the move
        # exists, just not until his game ends -- say so instead of "nobody
        # is worth less".
        unlocked = (set_starters - same_position) | set(handcuffs) | (needed or set())
        for candidate in _droppable([*players, target], slots, unlocked, weeks_left):
            if candidate.get("player_id") == target.get("player_id"):
                continue
            if str(candidate.get("player_id")) in locked_ids and _outvalues(
                    target, candidate, players, slots, weeks_left):
                return None, (
                    f"Drop {candidate['name']} once his game is over — he is the drop, but a "
                    "player whose game has started cannot be dropped until then.")
            break
    return None, (
        f"Nobody on your bench is worth less than {target['name']} rest-of-season "
        "— a one-week pickup at best, not worth a permanent drop."
    )


def _at_risk_handcuffs(players: list[dict], slots: dict[str, int],
                       set_starters: set[str]) -> dict[str, str]:
    """``{bench player id: starter name}`` for the backups of an at-risk
    starter: same team and position as a starter (set or in the best lineup)
    who is questionable / doubtful / out, or did not practise last. Not
    droppable while the starter's week is open: week 14 2026, Friday, the
    waiver tool paired Kyle Monangai with dropping Sione Vaki while Jahmyr
    Gibbs had two DNPs -- Gibbs sat, Vaki started."""
    from .late_risk import _practice
    from .projections import availability
    lineup = {id(p) for p in starting_lineup(players, slots)}
    starters = [p for p in players
                if id(p) in lineup or str(p.get("player_id")) in set_starters]
    at_risk = [s for s in starters
               if availability(s.get("injury_status")) != "healthy"
               or _practice(s)[0] == "DNP"]
    out: dict[str, str] = {}
    for s in at_risk:
        for p in players:
            if p is s or id(p) in lineup or str(p.get("player_id")) in set_starters:
                continue
            if (p.get("team") and p.get("team") == s.get("team")
                    and p.get("position") == s.get("position")
                    and p.get("position") in ("QB", "RB", "WR", "TE")):
                out[str(p.get("player_id"))] = s.get("name") or s.get("player_name") or ""
    return out


async def _attach_ros(players: list[dict], league: dict, season: int, week: int, db,
                      sink: dict | None = None, extra_ids: list[str] | None = None) -> bool:
    """Set ``ros_total`` (ROS + fantasy-playoff points) on each player, in place.

    Only the roster and the shortlisted targets — projecting the whole pool
    for the season would cost more than the drop decision is worth. A failure
    leaves the market-value ranking in charge. ``sink`` receives the entries
    and windows (``by_id``, ``meta``) for the rest-of-season claim gain.
    """
    from . import ros
    ids = [str(p["player_id"]) for p in players if p.get("player_id")]
    ids += [i for i in dict.fromkeys(extra_ids or []) if i not in set(ids)]
    if not ids:
        return False
    try:
        by_id, meta = await ros.ros_for_ids(ids, league=league, season=season, week=week, db=db)
    except Exception as e:
        logger.warning(f"ROS unavailable for waiver drops: {e}")
        return False
    if sink is not None:
        sink.update(by_id=by_id, meta=meta or {})
    for p in players:
        entry = by_id.get(str(p.get("player_id")))
        if entry:
            p["ros_total"] = entry["total_points"]
            if entry.get("weekly_points"):
                p["ros_weekly"] = entry["weekly_points"]
    return bool(by_id)


async def _needed_before(mine: list[dict], slots: dict[str, int], league: dict,
                         season: int, week: int, db) -> set[str]:
    """Ids of my players the lineup of the current week still needs when
    ``week`` is a later one: dropping them for it would cost points sooner.

    Week 17 looked at from Wednesday of week 16, 2026: "add SF, drop Sean
    Tucker", who was in that Sunday's best lineup.
    """
    from .news_signals import current_week
    now_week = current_week(db) if db is not None else None
    if not isinstance(now_week, int) or not week or week <= now_week:
        return set()
    rows = [{"player_id": p.get("player_id"), "position": p.get("position")} for p in mine]
    if not await _attach_ros(rows, league, season, now_week, db):
        return set()
    full = _week_total(rows, slots, now_week)
    return {str(p["player_id"]) for p in rows
            if full - _week_total([o for o in rows if o is not p], slots, now_week) > 0.05}


def _stash_shortlist(pool: list[dict]) -> list[dict]:
    """The free agents worth projecting for next week, by position."""
    out: list[dict] = []
    for position, limit in _STASH_POOL.items():
        rows = [p for p in pool if p.get("position") == position]
        rows.sort(key=lambda p: -float(p.get("projected_points") or 0.0))
        out.extend(rows[:limit])
    return out


async def _next_week_stashes(pool: list[dict], mine: list[dict], slots: dict[str, int],
                             league: dict, season: int, week: int, db, *,
                             set_starters: set[str], open_spots: int, locked_ids: set[str],
                             teamless: list[dict], weeks_left: int) -> list[dict]:
    """Free agents who improve NEXT week's lineup, to be added before they lock.

    The targets are judged on this week's lineup, so a defense that is no help
    now and the best one for next week's final was never shown -- and once its
    game kicks off it sits on waivers until the waiver-day run, where the
    priority decides. ``add_by`` is that kickoff.
    """
    import copy
    rows = [copy.copy(p) for p in _stash_shortlist(pool)
            if (p.get("waiver_timing") or {}).get("instant_add")]
    if not rows or not await _attach_ros(rows, league, season, week, db):
        return []
    nxt = week + 1
    base = _week_total(mine, slots, nxt)
    out: list[dict[str, Any]] = []
    for p in rows:
        gain = round(_week_total([*mine, p], slots, nxt) - base, 1)
        if gain < _MEANINGFUL_UPGRADE:
            continue
        drop, note = _pair_drop(p, mine, slots, set_starters, open_spots, locked_ids, teamless,
                                weeks_left)
        out.append({
            "player_id": p.get("player_id"), "name": p.get("name"), "position": p.get("position"),
            "team": p.get("team"), "week": nxt,
            "projected_points_next_week": round(_week_points(p, nxt), 1), "gain_next_week": gain,
            "add_by": p.get("kickoff"), "add_by_local": p.get("kickoff_local"),
            "drop": drop, "drop_note": note,
            "note": (f"+{gain} in week {nxt}: free agent until he kicks off "
                     f"{(p.get('kickoff_local') or 'this week')[:16]}, on waivers after that"),
        })
    out.sort(key=lambda r: -r["gain_next_week"])
    return out[:_MAX_STASHES]


def _is_claimable(row: dict) -> bool:
    position = (row.get("position") or "").upper()
    if position not in CLAIMABLE_POSITIONS:
        return False
    if (row.get("status") or "") in _INACTIVE_STATUSES:
        return False
    return bool(normalize_team(row.get("team_id")))


def _to_projection_input(
    row: dict, opponents: dict[str, str], injury_index: dict | None = None
) -> dict | None:
    team = normalize_team(row.get("team_id"))
    position = (row.get("position") or "").upper()
    if not team:
        return None
    # A team defense is named by its team, not by whatever placeholder the
    # athlete cache carries for it ("Player-CAR").
    name = team if position in ("DEF", "DST") else row.get("full_name")
    if not name:
        return None
    opponent = opponents.get(team)
    if not opponent:
        return None  # on bye, or the schedule cache has not reached this week
    player = {
        "name": name, "position": position, "team": team,
        "opponent": opponent, "player_id": row.get("id"),
    }
    # Same sources as the briefing, worst case wins. Without it every player
    # projected at full health: an Out free agent could rank as an upgrade and
    # an Out starter of yours set the bar a claim had to clear.
    injury = injury_for_row(row, injury_index if injury_index is not None else {})
    if injury:
        player["injury"] = {"status": injury["status"]}
    return player


_REPLACES_FIELDS = ("player_id", "name", "position", "projected_points", "kickoff",
                    "kickoff_local")
_MAX_HANDCUFFS = 5


def _replaces(players: list[dict], slots: dict[str, int], target: dict) -> dict | None:
    """The player ``target`` pushes out of the best lineup, or None when he
    takes an empty seat (adding one player moves at most one out)."""
    def ids(lineup):
        return {str(p.get("player_id")) for p in lineup}
    after = ids(starting_lineup([*players, target], slots))
    gone = [p for p in starting_lineup(players, slots) if str(p.get("player_id")) not in after]
    return {k: gone[0].get(k) for k in _REPLACES_FIELDS} if gone else None


async def _cover_claims(mine_scored: list[dict], open_mine: list[dict], open_slots: dict[str, int],
                        my_proj: dict | None, my_inputs: list[dict], pool_proj: dict | None,
                        pool_inputs: list[dict], games: dict, previous_games: dict,
                        last_dropped: dict, *, league: dict, rosters: list[dict], mine: dict, db,
                        season: int, week: int, now: datetime) -> dict[str, dict]:
    """Free agents worth claiming as cover for a starter who may sit, by
    player id: ``{player (the starter), slot, play_probability, role,
    expected_points, gain, enter_by_local}``.

    The lineup gain asks who beats a starter. A starter with an availability
    question raises a second one: who takes his slot if he is ruled out. Week
    17 2026, Mike Evans (Q) in the final: the briefing's plan led with a claim
    on Harrison Wallace III as his fallback, and this list did not carry
    Wallace at all, because he beat nobody who was starting. The same planner
    (`late_risk`) is asked here, with the pool this tool has projected, so
    both name the same claims: every one it prices at `COVER_MEDIUM_GAIN`
    expected points or more over the plan without it.
    """
    from . import late_risk
    from .lineup_slots import expand_slots
    from .win_probability import mean_optimal_lineup

    proj_rows = {(p.get("player"), p.get("team")): p for p in (my_proj or {}).get("projections") or []}
    inputs = {(i.get("name"), i.get("team")): i for i in my_inputs}

    def shaped(p: dict, slot: str | None = None) -> dict:
        key = (p.get("name"), p.get("team"))
        row = late_risk.from_projection(proj_rows.get(key) or {**p, "player": p.get("name")},
                                        inputs.get(key), games, now, slot)
        return {**row, "value": p.get("value")}

    slot_list = expand_slots(open_slots)
    seated = mean_optimal_lineup(open_mine, slot_list)
    starters = [shaped(p, slot) for slot, p in zip(slot_list, seated, strict=True) if p]
    started = {id(p) for p in seated if p}
    bench = [shaped(p) for p in mine_scored if id(p) not in started and not p.get("locked")]
    if not late_risk.needed_positions(starters):
        return {}
    free_agents = late_risk.free_agent_rows(
        (pool_proj or {}).get("projections") or [], pool_inputs, games, previous_games,
        last_dropped, league, now)
    block = await late_risk.build_block(
        starters, bench, league=league, rosters=rosters, mine=mine, db=db, season=season,
        week=week, now=now, free_agents=free_agents)
    cover: dict[str, dict] = {}
    for plan in block.get("at_risk") or []:
        for row in plan.get("waiver_claims") or []:
            pid = str(row.get("player_id"))
            gain = row.get("gain")
            if gain is None or gain < COVER_MEDIUM_GAIN or cover.get(pid, {}).get("gain", 0.0) >= gain:
                continue
            cover[pid] = {
                "player": plan["player"], "slot": plan.get("slot"),
                "play_probability": plan.get("play_probability"),
                # fallback: he takes the slot if the inactives rule the starter
                # out; starter: he locks before that and would start outright.
                "role": row["role"], "expected_points": row["expected_points"], "gain": gain,
                "enter_by_local": row.get("claim_processes_at_local"),
            }
    return cover


def _handcuffs(trending: list[dict], db, mine: dict, mine_scored: list[dict],
               slots: dict[str, int], taken: set[str], pool_scored: list[dict],
               games: dict, previous_games: dict, last_dropped: dict, league: dict,
               now: datetime) -> list[dict]:
    """Free agents trending up behind one of your starters (`trending_backups`,
    the rule `get_league_changes` flags as ``trending_backup``)."""
    from .handcuff_tools import trending_backups
    if not trending:
        return []
    starters = [str(p) for p in (mine.get("starters") or []) if p and str(p) != "0"]
    if not starters:  # no lineup set yet: the best one stands in
        starters = [str(p.get("player_id")) for p in starting_lineup(mine_scored, slots)]
    ids = [str(t.get("player_id")) for t in trending
           if t.get("player_id") and str(t.get("player_id")) not in taken]
    if not ids or not starters:
        return []
    rows = db.get_athletes_by_ids(ids)
    athletes = db.get_athletes_by_ids(starters)
    free = [t for t in trending if str(t.get("player_id")) in rows
            and _is_claimable(rows[str(t.get("player_id"))])]
    projected = {str(p.get("player_id")): p for p in pool_scored}
    out: dict[str, dict] = {}
    for b in trending_backups(free, rows, starters, athletes):
        tid = b["player_id"]
        if tid in out:
            continue
        row = rows.get(tid) or {}
        starter = athletes.get(b["starter_id"]) or {}
        name = row.get("full_name") or tid
        behind = starter.get("full_name") or b["starter_id"]
        game = games.get(b["team"]) or {}
        timing = waiver_status(
            league, kickoff=parse_kickoff(game.get("kickoff")),
            previous_kickoff=parse_kickoff((previous_games.get(b["team"]) or {}).get("kickoff")),
            dropped_at=last_dropped.get(tid), now=now)
        proj = projected.get(tid) or {}
        out[tid] = {
            "player_id": tid, "player": name, "position": b["position"], "team": b["team"],
            "behind": behind, "behind_player_id": b["starter_id"],
            "trending_adds": b["adds"], "depth_chart_order": b["depth_chart_order"],
            "availability": "free_agent",
            "waiver_timing": timing,
            "projected_points": proj.get("projected_points"),
            "reason": (f"Backs up your starter {behind} ({b['position']}, {b['team']}); "
                       f"trending +{b['adds']} adds — the contingency if {behind} misses "
                       "time, not a lineup upgrade this week."),
        }
    rows_ = sorted(out.values(), key=lambda h: (-h["trending_adds"],
                                                h["depth_chart_order"] or 99))
    return rows_[:_MAX_HANDCUFFS]


async def get_waiver_targets(
    league_id: str,
    roster_id: int | None = None,
    user_id: str | None = None,
    week: int | None = None,
    season: int | None = None,
    positions: list[str] | None = None,
    limit: int = 12,
) -> dict:
    """Rank this league's free agents by how much they would upgrade your lineup."""
    from . import sleeper_tools
    from .briefing_tools import _scoring_label, _scoring_ppr
    from .projections import get_projection_engine, project_players
    from .scoring import league_scoring

    db = get_shared_db()
    # The engine reads teammates' statuses and the news text from the
    # database (depth pricing, QB coupling, news flags): hand it the handle
    # if nothing has yet, without logging the whole pool for the retro.
    try:
        get_projection_engine(db)
    except Exception as e:  # the projection degrades to "everyone available"
        logger.debug(f"projection engine without a database: {e}")

    if week is None or season is None:
        state = await sleeper_tools.get_nfl_state()
        nfl_state = (state or {}).get("nfl_state") or {}
        week = week or int(nfl_state.get("week") or 1)
        season = season or int(nfl_state.get("season") or 0)

    league_resp, rosters_resp = await asyncio.gather(
        sleeper_tools.get_league(league_id), sleeper_tools.get_rosters(league_id)
    )
    league = (league_resp or {}).get("league") or {}
    scoring_exact = league_scoring(league)  # "0.5" + the full scoring_settings
    num_teams = int(league.get("total_rosters") or 12)
    slots = slot_counts(league.get("roster_positions"))
    rules = waiver_rules(league)
    is_faab = rules["waiver_type"] == "faab"
    # Sleeper waiver_type 0 is rolling priority: a successful claim moves you
    # to the back of the order, so every claim has a real cost.
    rolling = not is_faab and (league.get("settings") or {}).get("waiver_type") == 0

    # Who is a free agent is only as good as the rosters: a failed fetch left
    # everyone "available", and a day-old snapshot offers players already added.
    roster_state = sleeper_tools.roster_freshness(rosters_resp)
    unavailable_reason = sleeper_tools.availability_error(roster_state)
    if unavailable_reason:
        return create_success_response({
            "success": False, "error": unavailable_reason,
            "stale": roster_state["stale"],
            "snapshot_age_seconds": roster_state["snapshot_age_seconds"],
        })
    rosters = roster_state["rosters"]
    mine, error = sleeper_tools.find_roster(rosters, league_id, roster_id, user_id,
                                            purpose="advise")
    if error:
        return create_success_response({"success": False, "error": error})
    assert mine is not None  # find_roster returns a roster whenever there is no error
    roster_id = mine["roster_id"]

    # Everything anyone rosters is off the table — including other teams' IR and
    # taxi players, who are owned even though they cannot be started.
    taken: set[str] = set()
    for roster in rosters:
        for key in ("players", "reserve", "taxi"):
            taken.update(str(p) for p in (roster.get(key) or []))

    freshness = db.get_data_freshness()

    opponents: dict[str, str] = {}
    for team, opp in db.get_week_opponents(season, week).items():
        canon_team, canon_opp = normalize_team(team), normalize_team(opp)
        if canon_team and canon_opp:
            opponents[canon_team] = canon_opp
    if not opponents:
        return create_success_response({
            "success": False,
            "error": (f"No cached schedule for {season} week {week} — run the "
                      "prefetch (NFL_MCP_PREFETCH=1) or call get_team_schedule first."),
            "season": season, "week": week,
        })

    # Only positions this league actually starts. Offering a kicker to a league
    # with no K slot is not a marginal call, it is a wrong answer — and with an
    # empty replacement level every kicker looked like a +9.5 upgrade.
    startable = {p for p, count in slots.items() if count > 0}
    if positions:
        wanted = [p.upper() for p in positions]
    else:
        wanted = [p for p in CLAIMABLE_POSITIONS if p in startable]
    if not wanted:
        return create_success_response({
            "success": False,
            "error": (f"League {league_id} starts none of {CLAIMABLE_POSITIONS} — "
                      "nothing to claim for."),
        })
    # Every athlete at these positions, rostered ones included: who a team's
    # starting kicker is does not depend on whether he is available, and a
    # backup kicker is no claim just because the starter is owned.
    position_rows = db.get_athletes_by_positions(wanted)
    pool_rows = playing_options(
        [row for row in position_rows if row["id"] not in taken and _is_claimable(row)],
        reference=position_rows,
    )
    # Players without an NFL team cannot be projected (no game), so they are
    # not ranked -- by design -- but the fantasy-relevant ones are named, so
    # their absence is not read as "nobody worth adding" (or as "rostered").
    unsigned = unsigned_free_agents(position_rows, taken, wanted)
    injury_index = status_carryover.injury_index(db, season=season, week=week)
    pool_inputs = [
        p for row in pool_rows if (p := _to_projection_input(row, opponents, injury_index))
    ]

    # My own roster, for the bar a claim has to clear. Reserve/taxi are excluded
    # for the same reason as in the briefing: they cannot hold a starting slot.
    unavailable = {str(p) for p in (mine.get("reserve") or [])}
    unavailable |= {str(p) for p in (mine.get("taxi") or [])}
    my_rows = db.get_athletes_by_ids(
        [str(p) for p in (mine.get("players") or []) if str(p) not in unavailable]
    )
    my_inputs = [
        p for row in my_rows.values()
        if (p := _to_projection_input(row, opponents, injury_index))
    ]
    # Released players have no game, so no projection input: named here and
    # put first on the drop list instead of vanishing from it.
    teamless = teamless_rostered(list(my_rows), my_rows, mine.get("reserve"))

    my_proj = await project_players(
        my_inputs, scoring=scoring_exact, num_teams=num_teams, season=season, week=week
    )
    pool_proj = await project_players(
        pool_inputs, scoring=scoring_exact, num_teams=num_teams, season=season, week=week
    )

    def _named(result, inputs):
        by_name = {(p["name"], p["team"]): p["player_id"] for p in inputs}
        status_of = {(p["name"], p["team"]): (p.get("injury") or {}).get("status") for p in inputs}
        return [
            {
                "player_id": by_name.get((p["player"], p["team"])),
                "injury_status": status_of.get((p["player"], p["team"])),
                "name": p["player"], "position": p["position"], "team": p["team"],
                "opponent": p["opponent"],
                "projected_points": p["projected_points"],
                "floor": p["floor"], "ceiling": p["ceiling"],
                "confidence": p["confidence"],
                "base_source": (p.get("breakdown") or {}).get("base_source"),
                # How safe his role is: usage read, news, borrowed volume.
                "role_trend": p.get("role_trend"),
                "role_security": news_signals.role_security(p),
                **({"qb_context": p["qb_context"]} if p.get("qb_context") else {}),
            }
            for p in (result or {}).get("projections") or []
        ]

    mine_scored = _named(my_proj, my_inputs)
    pool_scored = _named(pool_proj, pool_inputs)

    # Kickoffs decide what can still change. A player whose game has started
    # is locked in or out of your lineup and cannot be dropped; a free agent
    # whose claim lands after his kickoff is worth nothing this week.
    now = _now()
    games = week_games(db, season, week)
    previous_games = week_games(db, season, week - 1) if week and week > 1 else {}
    for p in (*mine_scored, *pool_scored):
        lock = game_lock(games.get(p["team"]), now)
        p.update({k: lock[k] for k in _LOCK_FIELDS})
    locked_mine = {str(p.get("player_id")) for p in mine_scored if p.get("locked")}

    # When each free agent was last dropped, for his clear-day window. The
    # transaction log only carries completed moves, which is all a drop needs.
    # Both weeks and the trending feed are independent reads, fetched together
    # (an empty week is retried with a back-off inside get_transactions).
    tx_weeks = sorted({week, max(1, (week or 1) - 1)})
    *tx_resps, trend = await asyncio.gather(
        *(sleeper_tools.get_transactions(league_id, week=wk) for wk in tx_weeks),
        sleeper_tools.get_trending_players(trend_type="add", limit=100),
        return_exceptions=True,
    )
    last_dropped: dict = {}
    try:
        for txns in tx_resps:
            if isinstance(txns, BaseException):
                raise txns
            for pid, when in latest_drops((txns or {}).get("transactions")).items():
                if pid not in last_dropped or when > last_dropped[pid]:
                    last_dropped[pid] = when
    except Exception as e:  # timing degrades to game locks only
        logger.debug(f"transactions unavailable for waiver timing: {e}")

    # Rest-of-season market value, so a drop weighs more than one week. The
    # answer without it is still useful, so a failed fetch only degrades.
    values_ok = False
    try:
        service = get_values_service(db)
        fmt = league_format_from_settings(league)
        values = await service.get_values(
            fmt["ppr"], fmt["num_qbs"], fmt["num_teams"], fmt["is_dynasty"])
        # Scaled by this league's scoring beyond PPR, exactly as
        # recommend_faab_bid does, so both tools quote one value per player.
        model = fmt.get("scoring_model")
        for p in (*mine_scored, *pool_scored):
            hit = service.lookup(values, player_id=p.get("player_id"),
                                 name=p.get("name"), position=p.get("position"))
            mult = model.value_multiplier(p.get("position")) if model is not None else 1.0
            p["value"] = (round(float(hit["value"]) * mult)
                          if hit and hit.get("value") is not None else None)
        values_ok = bool((values or {}).get("list"))
    except Exception as e:
        logger.warning(f"player values unavailable for waiver drops: {e}")
    whole_slots = lineup_slots(league.get("roster_positions"))
    # Scored against what can still move: with nothing locked this is the
    # whole roster and every slot.
    open_mine, open_slots = _without_locked_starters(
        mine_scored, whole_slots, mine.get("starters"), league.get("roster_positions"))
    base_total = starting_lineup_total(open_mine, open_slots)
    # The weakest player actually starting where each position could play.
    levels = lineup_bars(open_mine, open_slots)

    trending: dict[str, int] = {}
    trend_rank: dict[str, int] = {}
    try:
        if isinstance(trend, BaseException):
            raise trend
        for entry in (trend or {}).get("trending_players") or []:
            pid = entry.get("player_id")
            if pid:
                trending[str(pid)] = int(entry.get("count") or 0)
                trend_rank.setdefault(str(pid), len(trend_rank))
    except Exception as e:  # additive signal; never fail the answer on it
        logger.debug(f"trending adds unavailable for waiver targets: {e}")

    # Without live Vegas lines, defenses and kickers are priced off a constant,
    # so every one of them projects identically and "ranking" them is noise.
    # Say so rather than emitting a confident order over indistinguishable rows.
    vegas_active = bool((pool_proj or {}).get("vegas_active"))
    # Since the engine prices K/DEF off the season's offense read when there
    # are no lines, only a position still sitting on the constant is noise.
    priced = {c["position"] for c in pool_scored if c.get("base_source") == "offense_rank"}
    undifferentiated = set() if vegas_active else {"K", "DEF", "DST"} - priced

    targets = []
    for candidate in pool_scored:
        position = candidate["position"]
        level = levels.get(position, 0.0)
        pid = str(candidate.get("player_id"))
        # When an add would actually land, against his kickoff.
        timing = waiver_status(
            league,
            kickoff=parse_kickoff(candidate.get("kickoff")),
            previous_kickoff=parse_kickoff(
                (previous_games.get(candidate["team"]) or {}).get("kickoff")),
            dropped_at=last_dropped.get(pid), now=now,
        )
        # Scored on the whole lineup, FLEX included, rather than against the
        # per-position bar — see `lineup_gain`.
        upgrade = round(lineup_gain(open_mine, open_slots, candidate, base_total), 1)
        adds = trending.get(pid, 0)
        if timing["in_time_for_kickoff"] is False:
            # His game has started, or the claim processes after it: a
            # one-week pickup that cannot play this week.
            verdict = "too_late"
        elif position in undifferentiated:
            verdict = "no_signal"
        elif upgrade >= _MEANINGFUL_UPGRADE:
            verdict = "upgrade"
        # A projection this close is a coin flip, but a player the league is
        # adding in bulk is usually one carrying news we have not priced yet —
        # worth a speculative claim rather than a start. Only near replacement
        # level though: hype does not make a clearly worse player a claim.
        # The lineup gain never goes below zero, so "close" is still measured
        # against the position's bar.
        elif adds > 0 and candidate["projected_points"] - level >= -_MEANINGFUL_UPGRADE:
            verdict = "speculative"
        else:
            verdict = "no"
        targets.append({
            **candidate,
            "replacement_level": round(level, 1),
            "upgrade_points": upgrade,
            "trending_adds": adds,
            "verdict": verdict,
            "waiver_timing": timing,
            # The order: the lineup gain, nudged by role security.
            "rank_score": round(upgrade + _ROLE_SECURITY_POINTS * _security(candidate), 2),
        })

    # Cover for a starter who may sit: no lineup gain while he is in it, and
    # the fallback the week's plan counts on if he is ruled out.
    try:
        covering = await _cover_claims(
            mine_scored, open_mine, open_slots, my_proj, my_inputs, pool_proj, pool_inputs,
            games, previous_games, last_dropped, league=league, rosters=rosters, mine=mine,
            db=db, season=season, week=week, now=now)
    except Exception as e:  # additive
        logger.warning(f"cover claims unavailable for waiver targets: {e}")
        covering = {}
    for t in targets:
        cover = covering.get(str(t.get("player_id")))
        if not cover or t["verdict"] in ("too_late", "no_signal"):
            continue
        t["covers"] = cover
        if t["verdict"] == "upgrade":
            t["rank_score"] = round(t["rank_score"] + cover["gain"], 2)
        else:
            # Ordered by the gain alone, as the plan orders them: the role
            # nudge put a second-best cover ahead of the claim the briefing's
            # plan leads with. `role_security` stays on the row.
            t["verdict"] = "cover"
            t["rank_score"] = round(t["upgrade_points"] + cover["gain"], 2)

    targets.sort(key=lambda t: (t["rank_score"], t["upgrade_points"], t["trending_adds"]),
                 reverse=True)
    top = [t for t in targets if t["verdict"] in ("upgrade", "cover", "speculative")][:limit]
    # Would-be upgrades that cannot make it into this week's lineup, so their
    # absence from `targets` is explained rather than silent.
    too_late = [
        {"name": t["name"], "position": t["position"], "team": t["team"],
         "upgrade_points": t["upgrade_points"], "kickoff_local": t["kickoff_local"],
         "reason": ("game already started" if t.get("locked") else
                    f"claim processes {t['waiver_timing']['claim_processes_at_local']}, "
                    "after his kickoff")}
        for t in targets
        if t["verdict"] == "too_late" and t["upgrade_points"] >= _MEANINGFUL_UPGRADE
    ][:5]

    # Whom each target pushes out of the best lineup (None: he fills an empty
    # seat). With a FLEX the man who leaves need not share his position.
    for target in top:
        target["replaces"] = _replaces(open_mine, open_slots, target)

    # Who you would drop: bench players only, least worth keeping first. Stashed
    # players are left out — dropping an IR spot is a different decision.
    ros_data: dict = {}
    # The ROS roster is every active roster id, not just who projects this
    # week: a bye player (no opponent -> no projection input) vanished for the
    # whole season and inflated every claim's ros_gain in a bye week. Reserve
    # players count too — their ROS carries the absence and the weeks after it
    # (as the trade tools already do) — they only sit out this week's lineup.
    taxi_ids = {str(p) for p in (mine.get("taxi") or [])}
    reserve_ids = {str(p) for p in (mine.get("reserve") or [])}
    ros_roster_ids = [str(p) for p in (mine.get("players") or [])
                      if p and str(p) != "0" and str(p) not in taxi_ids]
    ros_ok = await _attach_ros([*mine_scored, *top], league, season, week, db, sink=ros_data,
                               extra_ids=ros_roster_ids)

    # Both horizons for every target — this week's lineup gain and the
    # rest-of-season one — judged by the same rule recommend_faab_bid uses,
    # so the two tools cannot disagree about the same player.
    ros_by_id = ros_data.get("by_id") or {}
    windows = (ros_data.get("meta") or {}).get("windows") or {}
    ros_weeks = sorted(set(windows.get("regular") or []) | set(windows.get("playoff") or []))
    weeks_left = len(ros_weeks) if ros_weeks else None
    mine_ros = [sits_out_week(ros_by_id[pid], week) if pid in reserve_ids else ros_by_id[pid]
                for pid in ros_roster_ids if pid in ros_by_id]
    for target in top:
        entry = ros_by_id.get(str(target.get("player_id")))
        ros_gain = None
        if entry and mine_ros and ros_weeks:
            ros_gain = ros.lineup_gains(mine_ros, entry, whole_slots, week, ros_weeks)["ros_gain"]
        target["claim_worth"] = horizon_worth(target["upgrade_points"], ros_gain,
                                              len(ros_weeks) if ros_gain is not None else None,
                                              (target.get("covers") or {}).get("gain"))
        target["ros_gain"] = ros_gain

    # Non-FAAB leagues: claim now, wait for free agency, or leave him — one
    # helper, shared with recommend_faab_bid.
    for target in top:
        pid = str(target.get("player_id"))
        combined = target["claim_worth"]
        worth = (combined["worth"] if combined["ros_worth"] is not None
                 else _claim_worth(target["verdict"], target["upgrade_points"],
                                   (target.get("covers") or {}).get("gain")))
        target["waiver_strategy"] = priority_strategy(
            league, mine, worth=worth,
            demand=trend_demand(trend_rank.get(pid)),
            kickoff=parse_kickoff(target.get("kickoff")),
            previous_kickoff=parse_kickoff(
                (previous_games.get(target["team"]) or {}).get("kickoff")),
            dropped_at=last_dropped.get(pid), now=now,
            this_week=combined["this_week_only"],
        )
    # A move made now for a later week must not cost this week's lineup.
    needed = await _needed_before(mine_scored, whole_slots, league, season, week, db)
    injured_held = [p for p in mine_scored if misses_this_week(p.get("injury_status"))]
    set_starters = {str(p) for p in (mine.get("starters") or []) if p}
    # A player whose game has started cannot be dropped until it ends.
    drops = [{**as_drop(t), "reason": t["reason"]} for t in teamless] + _droppable(
        mine_scored, whole_slots, set_starters | locked_mine | needed, weeks_left)[:_MAX_DROP_CANDIDATES]
    roster_size = sum(
        1 for slot in league.get("roster_positions") or [] if slot not in _NON_ROSTER_SLOTS
    )
    active_count = sum(1 for p in (mine.get("players") or []) if str(p) not in unavailable)
    open_spots = max(0, roster_size - active_count) if roster_size else 0
    for target in top:
        drop, note = _pair_drop(target, mine_scored, whole_slots, set_starters, open_spots,
                                locked_mine, teamless, weeks_left, needed)
        target["drop"] = drop
        target["drop_note"] = note

    # Free agents for next week's lineup who lock before the next waiver run.
    stashes: list[dict] = []
    if ros_ok and week + 1 in ros_weeks:
        timing_of = {str(t.get("player_id")): t["waiver_timing"] for t in targets}
        try:
            stashes = await _next_week_stashes(
                [{**p, "waiver_timing": timing_of.get(str(p.get("player_id")))} for p in pool_scored],
                mine_scored, whole_slots, league, season, week, db, set_starters=set_starters,
                open_spots=open_spots, locked_ids=locked_mine, teamless=teamless,
                weeks_left=weeks_left or 1)
        except Exception as e:  # additive
            logger.warning(f"next-week stashes unavailable: {e}")

    # Worth a claim: what the waiver strategy says to act on (claim now / add
    # now); in a FAAB league, a real lineup upgrade or the cover for a starter
    # who may sit. Speculative adds and "wait"/"dont_bother" targets are
    # listed but not counted as claims.
    worth_claim = [
        t for t in top
        if ((t.get("waiver_strategy") or {}).get("recommendation") in ("claim_now", "add_now")
            if t.get("waiver_strategy") is not None else t["verdict"] in ("upgrade", "cover"))
    ]
    claimed = {id(t) for t in worth_claim}
    cover_claims = [t for t in worth_claim if t["verdict"] == "cover"]
    covered = sorted({t["covers"]["player"] for t in cover_claims})
    speculative = [t for t in top if id(t) not in claimed and t["verdict"] == "speculative"]

    # Free-agent backups of your starters the league is adding: insurance,
    # not points this week, so listed apart and never ranked into `targets`.
    try:
        trend_rows = ([] if isinstance(trend, BaseException)
                      else (trend or {}).get("trending_players") or [])
        handcuffs = _handcuffs(
            trend_rows, db, mine, mine_scored, whole_slots, taken, pool_scored, games,
            previous_games, last_dropped, league, now)
    except Exception as e:  # additive
        logger.debug(f"handcuffs unavailable for waiver targets: {e}")
        handcuffs = []

    my_position = (mine.get("settings") or {}).get("waiver_position")
    my_position = my_position if isinstance(my_position, int) and my_position > 0 else None

    empty_slots = sorted(
        position for position, count in slots.items()
        if count >= 1 and sum(1 for p in mine_scored if p["position"] == position) < round(count)
    )

    return create_success_response({
        "league": {
            "league_id": league_id, "name": league.get("name"),
            "scoring": _scoring_label(league), "ppr": _scoring_ppr(league),
            "scoring_used": scoring_exact.model.summary(),
            "num_teams": num_teams,
        },
        "season": season,
        "week": week,
        "roster_id": roster_id,
        "waiver_type": rules["waiver_type"],
        # Whether you can add a player now or have to wait for the waiver run.
        # Inferring this from the raw settings is how it got got wrong before.
        "waiver_rules": rules,
        # Where you stand in the claim order (non-FAAB). Each target carries
        # its own `waiver_strategy`: claim now, wait for free agency, or not.
        "waiver_priority": None if is_faab else {
            "waiver_position": my_position,
            "teams_ahead": my_position - 1 if my_position else None,
            "num_teams": num_teams,
            "rolling": rolling,
        },
        "pool_size": len(pool_scored),
        "data_freshness": freshness,
        "stale_data_warnings": _staleness_warnings(freshness),
        "positions_considered": sorted(wanted),
        # Unrostered players with no NFL team (released / unsigned), not
        # ranked: they score nothing until a team signs them.
        "unsigned_free_agents": unsigned,
        **({"unsigned_note": (
            f"{len(unsigned)} fantasy-relevant player(s) without an NFL team are free agents "
            "here but not ranked (no game to project until a team signs them): "
            + ", ".join(f"{u['name']} ({u['position']})" for u in unsigned))}
           if unsigned else {}),
        "vegas_active": vegas_active,
        "stale": roster_state["stale"],
        "snapshot_age_seconds": roster_state["snapshot_age_seconds"],
        "warnings": ([roster_state["warning"]] if roster_state["warning"] else []) + ([] if values_ok else [
            "No market values available — drops are ranked by this week's "
            "projection only."
        ]) + ([] if vegas_active or not undifferentiated else [
            "No live Vegas lines (set ODDS_API_KEY) — "
            + "/".join(sorted(undifferentiated & {"K", "DEF"}))
            + " priced off a constant, so they are reported as no_signal rather "
            "than ranked."
        ]) + ([] if vegas_active or not priced else [
            "No live Vegas lines — " + "/".join(sorted(priced))
            + " priced off the season's offense scoring instead."
        ]),
        "replacement_levels": {k: round(v, 1) for k, v in levels.items()},
        "targets": top,
        # No help this week, a better lineup next week, and locked onto waivers
        # at this week's kickoff (``add_by``).
        "next_week_stashes": stashes,
        # Bench players only (never a starter, never someone who misses just
        # this week), ranked by rest-of-season value and this week's
        # projection. Each target carries its own `drop`, paired only when he
        # is worth more than the player he costs.
        "drop_candidates": drops,
        # Rostered players with no NFL team (released / unsigned): drop now.
        "teamless_on_roster": teamless,
        "open_roster_spots": open_spots,
        # Out/doubtful players on your active roster, kept off the drop list.
        # Whether to hold, move to IR or cut them is not a one-week call.
        "injured_not_dropped": [
            {"name": p["name"], "position": p["position"], "injury_status": p["injury_status"]}
            for p in injured_held
        ],
        "thin_positions": empty_slots,
        # Your players whose game has started: fixed in (or out of) the
        # lineup, excluded from drops and from the bar a claim must clear.
        "locked_players": [
            {"name": p["name"], "position": p["position"], "kickoff_local": p["kickoff_local"],
             "game_status": p["game_status"]}
            for p in mine_scored if p.get("locked")
        ],
        # Would-be upgrades whose add cannot land before their kickoff.
        "too_late_for_this_week": too_late,
        # Not upgrades: free agents trending up who back up one of your
        # starters (same team and position; a WR on the same depth-chart
        # spot), most-added first -- the contingency if he goes down. Not
        # part of `targets` or its ranking.
        "handcuffs": handcuffs,
        # Drops are ranked mainly on rest-of-season points when available.
        "drop_ranking": "ros" if ros_ok else "market_value",
        # Ranked on this week's lineup gain; every target also carries the
        # rest-of-season gain (`ros_gain`, `claim_worth`), and its waiver
        # strategy weighs both — the same rule as recommend_faab_bid.
        "horizon": "this_week",
        "horizons_reported": ["this_week", "rest_of_season"],
        # Why two players with the same ROS total can carry different ros_gain.
        "ros_gain_explained": (
            "ros_gain sums, week by week, how much he would raise your best lineup: "
            "only the weeks he outscores the starter he would replace count. Two "
            "players with equal ROS totals differ when their byes and good weeks "
            "fall on different weeks relative to your current starter."
        ),
        "method": (
            "free agents (nobody in the league rosters them) projected for the "
            "coming week in this league's scoring, ranked by how many points they "
            "add to your best legal starting lineup (FLEX included). verdict cover: "
            "no lineup gain while your starter with an availability question plays, "
            "but the fallback for his slot if he is ruled out (covers: whom, P(plays), "
            "and gain, the expected points the claim adds to the week's plan -- the "
            "same plan as late_game_risk in get_weekly_briefing)"
        ),
        "claims_worth_making": len(worth_claim),
        "speculative_listed": len(speculative),
        "message": (
            (f"{len(worth_claim)} worth a claim"
             + (f" ({len(cover_claims)} as cover for {', '.join(covered)})" if cover_claims else "")
             + f", {len(speculative)} speculative"
             + (f", {len(top) - len(worth_claim) - len(speculative)} to wait on or skip"
                if len(top) > len(worth_claim) + len(speculative) else "")
             + f" (from {len(pool_scored)} free agents) in week {week}."
             if top else
             # An honest "nothing here" beats a ranked list of players who would
             # all make the lineup worse.
             f"Nothing on waivers beats your current starters in week {week} "
             f"({len(pool_scored)} free agents checked).")
            + ("" if is_faab else
               " Rolling waivers: a successful claim sends you to the back of the "
               "order — spend it on a real lineup upgrade, and add marginal players "
               "as free agents once they clear waivers."
               if rolling else " Priority waivers: spend position, not budget.")
        ),
    })
