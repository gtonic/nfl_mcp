"""Late-game risk: when a doubtful starter has to be decided, and on what.

A questionable starter is decided at his team's inactives, ~90 minutes before
his kickoff -- but only if a replacement is still movable then. Every
replacement locks at *its* kickoff. Mike Evans (SF, Monday night, Tue 02:15
Vienna time) questionable with every bench and free-agent option playing on
Sunday is the case this is for: by Monday's inactives the alternatives have
all locked, so the call has to be made before Sunday's earliest relevant
kickoff, on the injury report alone.

For each starter whose availability is in doubt (a Q/D/Out tag, a DNP latest
practice day, a news flag such as "unlikely to play" or "game-time
decision", gameday list not published yet) this works out:

- his kickoff, when his inactives are expected (kickoff - 90 min), his
  expected points (the calibrated projection: the questionable discount is
  already in it; when an availability news flag moves P(plays), P(plays) x
  his if-active points instead), what he scores *if active* (`projections.confirmed_active_mult`)
  and a P(plays) proxy (`PLAY_PROBABILITY`, the same 2023-25 practice backtest);
- the replacements that can take his slot: bench players and instant-add free
  agents, directly or by moving a flex starter into his slot, each with its
  kickoff and projection, and the drop an add would need on a full roster;
- three options and their expected points: **keep** him; **swap** before the
  replacement locks; **wait** until his inactives with a fallback that is still
  unlocked then (same-day games, a later kickoff) -- worth his expected points
  plus the fallback's in the share of weeks he sits (`wait_points`).
- **rearrange**: when his slot rules the only late fallback out (he sits in
  WR, the one player unlocked at his inactives is a back), a slot swap with
  an earlier starter (him to FLEX, the FLEX receiver to WR) made before the
  earlier of the two kickoffs keeps that fallback; "wait" is priced under
  that seating and the swap becomes the first step (``rearrange``) and the
  first deadline.

- **waiver_claims**: players on waivers whose claim lands before both
  kickoffs and who would beat every replacement above -- or, still unlocked at
  his inactives, the fallback "wait" counts on (`_claim_options`). Each is
  weighed: what the plan is worth if the claim goes through (as the fallback
  for "wait", or started outright) against the recommendation without it
  (``gain``). A claim cannot wait for the inactives and it can lose, so it
  never replaces the recommendation: when it adds `CLAIM_MARGIN` or more it
  becomes the first step (``claim``), with the recommendation as what to do
  if it does not go through.

Two at-risk starters never count on the same replacement, nor on dropping the
same player (`plan_contingencies`). ``start_first`` covers the opposite seat: an
at-risk player on the bench whose inactives come before the kickoff of the
starter preferred to him is worth starting until his list is out.

The recommendation is the best of the three; ``decision_deadline`` is the
earliest lock among the best replacements still unlocked (with "wait", the
fallback's kickoff). Times are UTC plus Europe/Vienna (``*_local``).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from .game_clock import LOCAL_TZ, game_lock, local_time, parse_kickoff, week_games
from .lineup_slots import normalize_slot, slot_accepts
from .practice_reports import no_designation_on_final
from .teams import normalize_team

logger = logging.getLogger(__name__)

# Teams declare inactives 90 minutes before kickoff; look a few minutes later.
INACTIVES_LEAD = timedelta(minutes=90)
CHECK_AFTER = timedelta(minutes=5)
# Time to make a move before a lock (open the app, add, drop, set the slot).
ACTION_MARGIN = timedelta(minutes=5)
# A swap has to beat keeping him by this much to be recommended outright:
# below it the two are inside the projection's noise.
SWAP_MARGIN = 1.0
# Replacements within this many points of the best one count as "the best"
# for the deadline: losing the top option by a few tenths is no deadline.
BEST_BAND = 1.0
MAX_REPLACEMENTS = 5
# Points a free-agent add that costs a drop has to clear over a bench option.
ADD_COST = 0.5
# With this many fantasy weeks left (this one included) or fewer, a drop is
# picked by projection, not by market value.
SHORT_HORIZON = 2
# Starting an at-risk bench player until his inactives means a second lineup
# move on game day; below this many points it is not worth the errand.
START_FIRST_MARGIN = 0.5

# P(he plays) by designation and practice week, from the 2023-25 practice
# backtest (`evals/backtest/practice_backtest.py`, see the table above
# `projections.QUESTIONABLE_REALISED`): Q + FP 86%, Q + LP 66%, Q + DNP 56%
# played; a single DNP so far is the mix of how such weeks end (2026 weeks
# 3-4: 14% DNP / 51% LP / 35% FP -> ~0.72); a Q with no practice line is the
# all-Q average (~0.68). Doubtful: 1 of 60 played.
PLAY_PROBABILITY = {
    "Q_FP": 0.86, "Q_REST": 0.86, "Q_LP": 0.66, "Q_DNP": 0.56, "Q_DNP_SINGLE": 0.72,
    "Q_NONE": 0.68, "doubtful": 0.02, "out": 0.0, "uncertain": 0.9,
    # No designation, but a DNP latest practice day (designations come with
    # the final report; a DNP on Wednesday is often rest).
    "healthy_dnp": 0.9,
    # ... once the final report is out and still gives him no designation:
    # every doubt about a game must be on it, so the DNP week was rest or
    # personal (Diggs, week 9 2026: DNP-DNP-DNP, nothing listed, played).
    # Heuristic, not backtested.
    "healthy_dnp_final": 0.97,
}
# News caps / floors on the proxy (`news_signals.AVAILABILITY_FLAGS`).
NEWS_CAP = {"ruled_out": 0.0, "unlikely_to_play": 0.25, "game_time_decision": 0.6}
NEWS_FLOOR = {"expected_to_play": 0.85}
_RISK_NEWS = {"ruled_out", "unlikely_to_play", "game_time_decision"}


def _now() -> datetime:
    return datetime.now(UTC)


def _flags(player: dict) -> set[str]:
    out = set()
    for f in player.get("news_flags") or []:
        if isinstance(f, dict) and f.get("conditional"):
            continue  # "a backup plan in case he is ruled out": not news
        name = f.get("flag") if isinstance(f, dict) else f
        if isinstance(name, str):
            out.add(name)
    return out


def _practice(player: dict) -> tuple[str | None, list[str]]:
    from .projections import _latest_practice, _practice_days
    days = _practice_days(player.get("practice_pattern"))
    latest = _latest_practice(player.get("practice_status"), days) or None
    return latest, days


def play_probability(player: dict) -> tuple[float, str]:
    """``(P(plays), basis)`` -- a proxy from the designation, the practice week,
    news flags and, once published, the gameday list (which settles it)."""
    p, basis, _ = _play_probability(player)
    return p, basis


def _play_probability(player: dict) -> tuple[float, str, bool]:
    """`play_probability` plus whether a news flag moved it (the projection
    does not price availability news: `news_signals` gives those flags
    ``model_mult`` 1.0)."""
    from .projections import availability
    gameday = (player.get("gameday_status") or "").lower()
    if gameday == "inactive":
        return 0.0, "gameday: inactive (published)", False
    if gameday == "active":
        return 1.0, "gameday: active (published)", False
    kind = availability(player.get("injury_status"))
    latest, days = _practice(player)
    if kind == "questionable":
        key = ("Q_DNP" if len(days) >= 2 else "Q_DNP_SINGLE") if latest == "DNP" else \
              f"Q_{latest}" if latest in ("FP", "REST", "LP") else "Q_NONE"
        p, basis = PLAY_PROBABILITY[key], f"questionable, practice {player.get('practice_pattern') or latest or 'none'}"
    elif kind in ("doubtful", "out", "uncertain"):
        p, basis = PLAY_PROBABILITY[kind], kind
    elif kind == "healthy" and latest == "DNP" and player.get("no_designation_on_final"):
        p, basis = (PLAY_PROBABILITY["healthy_dnp_final"],
                    "no designation on the final report, DNP latest practice")
    elif kind == "healthy" and latest == "DNP":
        p, basis = PLAY_PROBABILITY["healthy_dnp"], "no designation, DNP latest practice"
    elif kind == "healthy":
        p, basis = 1.0, "healthy"
    else:  # unrecognised designation: treated as questionable elsewhere too
        p, basis = PLAY_PROBABILITY["Q_NONE"], f"status {player.get('injury_status')!r}"
    flags = _flags(player)
    moved = False
    for flag, cap in NEWS_CAP.items():
        if flag in flags and p > cap:
            p, basis, moved = cap, f"{basis}; news: {flag.replace('_', ' ')}", True
    for flag, floor in NEWS_FLOOR.items():
        if flag in flags and p < floor and kind not in ("out", "doubtful"):
            p, basis, moved = floor, f"{basis}; news: {flag.replace('_', ' ')}", True
    return round(p, 2), basis, moved


def risk_reasons(player: dict) -> list[str]:
    """Why his availability is in doubt; empty when it is not."""
    from .projections import availability
    gameday = (player.get("gameday_status") or "").lower()
    if gameday == "active":
        return []
    reasons = []
    if gameday == "inactive":
        reasons.append("officially inactive")
    kind = availability(player.get("injury_status"))
    if kind not in ("healthy",):
        reasons.append(f"designation {player.get('injury_status')}")
    latest, _ = _practice(player)
    if latest in ("DNP", "LP"):
        reasons.append(f"practice {player.get('practice_pattern') or latest}")
    for flag in sorted(_flags(player) & _RISK_NEWS):
        reasons.append(f"news: {flag.replace('_', ' ')}")
    # A limited week with no designation is not a risk on its own, nor is a
    # DNP week once the final report is out without one (`healthy_dnp_final`).
    if reasons and kind == "healthy" and (latest != "DNP" or player.get("no_designation_on_final")) \
            and not (_flags(player) & _RISK_NEWS) and gameday != "inactive":
        return []
    return reasons


def if_active_points(player: dict) -> float | None:
    """His projection if he suits up: the pre-inactives discount swapped for
    the played-only share (`projections.confirmed_active_mult`)."""
    from .projections import confirmed_active_mult, practice_adjusted_mult
    proj = float(player.get("projected_points") or 0.0)
    status = player.get("injury_status")
    pre = practice_adjusted_mult(status, player.get("practice_status"), player.get("practice_pattern"))
    post = confirmed_active_mult(status, player.get("practice_status"), player.get("practice_pattern"))
    if pre <= 0.0:
        return None
    return round(max(proj, proj * post / pre), 1)


def wait_points(expected: float, if_active: float | None, p: float, fallback: float) -> float:
    """Expected points of starting him if he plays and ``fallback`` if not.

    ``expected`` already contains the share of weeks he sits, so that share is
    read back out of it (1 - expected / if-active) instead of taken from the
    P(plays) proxy: mixing the two credited the fallback twice and could price
    waiting above both outcomes (Burrow, week 16 2026: 21.1 with 20.6 if active
    and 16.3 for the fallback).
    """
    sits = min(1.0, max(0.0, 1.0 - expected / if_active)) if if_active else 1.0 - p
    return round(expected + sits * fallback, 1)


def _valuation(player: dict) -> tuple[float, float | None, float, str, str]:
    """``(expected, if active, P(plays), its basis, basis of expected)``."""
    p, basis, news_moved = _play_probability(player)
    expected = round(float(player.get("projected_points") or 0.0), 1)
    active_pts = if_active_points(player)
    expected_basis = "projection (designation and practice discount)"
    if news_moved and active_pts is not None:
        # The projection prices the designation and practice week only; when
        # news moved P(plays), keep = P(plays) x his if-active points.
        expected = round(p * active_pts, 1)
        expected_basis = "P(plays) x if-active points (news moved P(plays))"
    return expected, active_pts, p, basis, expected_basis


def _kick(player: dict) -> datetime | None:
    return parse_kickoff(player.get("kickoff"))


def _fmt(moment: datetime | None) -> str | None:
    """``Sun 18.10. 19:00`` in the user's zone."""
    return moment.astimezone(LOCAL_TZ).strftime("%a %d.%m. %H:%M") if moment else None


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z") if moment else None


def _usable(player: dict, at: datetime) -> bool:
    """Still movable at ``at`` (with time to make the move). Unknown kickoff:
    movable -- the recoverable error, as in `game_clock.game_lock`."""
    if player.get("locked"):
        return False
    kick = _kick(player)
    return kick is None or kick - ACTION_MARGIN > at


def _locks_at(*players: dict) -> datetime | None:
    times = [k for p in players if (k := _kick(p)) is not None]
    return min(times) if times else None


def _candidates(starter: dict, starters: list[dict], pool: list[dict]) -> list[dict]:
    """Every way to fill his slot: a pool player straight in, or a flex
    starter moved into his slot and the pool player into the flex."""
    slot = starter.get("slot")
    out = []
    for x in pool:
        if x.get("player_id") and x.get("player_id") == starter.get("player_id"):
            continue
        if slot_accepts(slot, x.get("position")):
            out.append({"in": x, "via": None, "moves": [
                {"player": x["name"], "from_slot": x["source"], "to_slot": slot},
                {"player": starter["name"], "from_slot": slot, "to_slot": "BENCH"}]})
            continue
        for f in starters:
            if f is starter or f.get("locked") or normalize_slot(f.get("slot")) == normalize_slot(slot):
                continue
            if slot_accepts(slot, f.get("position")) and slot_accepts(f.get("slot"), x.get("position")):
                out.append({"in": x, "via": f, "moves": [
                    {"player": f["name"], "from_slot": f["slot"], "to_slot": slot},
                    {"player": x["name"], "from_slot": x["source"], "to_slot": f["slot"]},
                    {"player": starter["name"], "from_slot": slot, "to_slot": "BENCH"}]})
                break
    return out


def _pick_drop(bench: list[dict], keep_ids: set, at: datetime, below: float | None = None,
               weeks_left: int | None = None, slot: str | None = None) -> dict | None:
    """The bench player an add would cost on a full roster, still unlocked at
    ``at``; Out players are a separate call. Never one who can take ``slot``
    and is projected at least as high as the add (``below``): he would be the
    better replacement.

    Market value decides while there is a season left (a 0-point week for a
    hurt WR1 is no reason to cut him); within `SHORT_HORIZON` weeks of the end
    it says nothing about the games still to play: what the remaining lineups
    lose without him does (``lineup_loss``, `_with_losses`), then the projection.
    """
    from .projections import availability

    def points(b):
        return float(b.get("projected_points") or 0.0)

    options = [b for b in bench if b.get("player_id") not in keep_ids and _usable(b, at)
               and availability(b.get("injury_status")) != "out"
               and (below is None or points(b) < below
                    or (slot is not None and not slot_accepts(slot, b.get("position"))))]
    if not options:
        return None
    if weeks_left is not None and weeks_left <= SHORT_HORIZON:
        return min(options, key=lambda b: (float(b.get("lineup_loss") or 0.0), points(b)))
    return min(options, key=lambda b: (
        b["value"] if isinstance(b.get("value"), (int, float)) else float("inf"), points(b)))


def _replacement_row(c: dict, his_check: datetime | None, drop: dict | None,
                     needs_drop: bool) -> dict:
    x, via = c["in"], c["via"]
    locks = _locks_at(x, via) if via else _kick(x)
    row = {
        "player": x["name"], "player_id": x.get("player_id"), "position": x.get("position"),
        "team": x.get("team"), "source": x["source"],
        "projected_points": round(float(x.get("projected_points") or 0.0), 1),
        "injury_status": x.get("injury_status"),
        "kickoff": _iso(_kick(x)), "kickoff_local": local_time(_kick(x)),
        "locks_at": _iso(locks), "locks_at_local": local_time(locks),
        # Still movable when his inactives are out: a fallback, not a guess.
        "unlocked_at_his_inactives": bool(his_check is None or locks is None
                                          or locks - ACTION_MARGIN > his_check),
    }
    if via is not None:
        # Not a straight swap: the flex starter moves into his slot.
        row["via"] = via["name"]
        row["moves"] = c["moves"]
    if x["source"] == "free_agent":
        row["add"] = "instant (free agent)"
        if needs_drop:
            row["drop"] = drop["name"] if drop else None
            row["drop_id"] = drop.get("player_id") if drop else None
            # An add made only once his list is out needs a drop still
            # unlocked then; otherwise it has to be made before the drop locks.
            if drop and his_check is not None and not _usable(drop, his_check):
                row["add_by"] = _iso(_kick(drop))
                row["add_by_local"] = local_time(_kick(drop))
    return row


def _viable(starter: dict, starters: list[dict], pool: list[dict], bench: list[dict],
            needs_drop: bool, check: datetime | None, now: datetime,
            taken: frozenset = frozenset(), weeks_left: int | None = None) -> list[tuple[float, dict]]:
    """``[(points, replacement row)]`` for his slot as the lineup is seated,
    best first, one row per player. ``taken``: ids another plan already uses."""
    rows = []
    for c in _candidates(starter, starters, pool):
        x, via = c["in"], c["via"]
        if x.get("player_id") in taken:
            continue
        if not _usable(x, now) or (via is not None and not _usable(via, now)):
            continue
        drop = None
        if x["source"] == "free_agent" and needs_drop:
            # Dropped when the add is made: now for a swap; a fallback's add
            # may wait for his inactives, so prefer a drop still movable then.
            later = check if check is not None and check > now else now
            keep_ids = {starter.get("player_id")} | taken
            points = float(x.get("projected_points") or 0.0)
            drop = (_pick_drop(bench, keep_ids, later, points, weeks_left, starter.get("slot"))
                    or _pick_drop(bench, keep_ids, now, points, weeks_left, starter.get("slot")))
            if drop is None:
                continue
        rows.append((float(x.get("projected_points") or 0.0), _replacement_row(c, check, drop, needs_drop)))
    # An add that costs a drop has to be worth it: within ADD_COST points a
    # bench player (or an open spot) comes first.
    rows.sort(key=lambda r: -(r[0] - (ADD_COST if r[1].get("drop") else 0.0)))
    seen: set = set()
    viable = []
    for value, row in rows:  # one row per player (the direct move wins)
        if row["player"] in seen:
            continue
        seen.add(row["player"])
        viable.append((value, row))
    return viable


def _rearrangement(starter: dict, starters: list[dict], pool: list[dict], bench: list[dict],
                   needs_drop: bool, check: datetime | None, now: datetime,
                   current_fallback: float | None, taken: frozenset = frozenset(),
                   weeks_left: int | None = None) -> dict | None:
    """The best slot swap with another (unlocked, earlier-or-same kickoff)
    starter that leaves a better fallback at his inactives than the current
    seating does, or None.

    Both keep starting -- the swap costs no points -- but it has to be made
    before the earlier of the two kickoffs locks either of them. Then his
    slot accepts what it did not: Mike Evans moved from WR to FLEX lets a
    same-game back be the Monday fallback; the WR who was in FLEX now sits
    in WR. Returns ``{fallback: (points, row), with, moves, act_by}``.
    """
    slot = starter.get("slot")
    best: dict[str, Any] | None = None
    best_value = float("-inf")
    for f in starters:
        if f is starter or f.get("locked") or not _usable(f, now) \
                or normalize_slot(f.get("slot")) == normalize_slot(slot):
            continue
        if not (slot_accepts(f.get("slot"), starter.get("position"))
                and slot_accepts(slot, f.get("position"))):
            continue
        moved = {**starter, "slot": f.get("slot")}
        other = {**f, "slot": slot}
        seated = [moved if s is starter else other if s is f else s for s in starters]
        fallbacks = [(v, r) for v, r in _viable(moved, seated, pool, bench, needs_drop, check, now,
                                                      taken, weeks_left)
                     if r["unlocked_at_his_inactives"]]
        if not fallbacks:
            continue
        value = fallbacks[0][0]
        if (current_fallback is not None and value <= current_fallback) \
                or value <= best_value:
            continue
        best_value, act_by = value, _locks_at(starter, f)
        best = {
            "fallback": fallbacks[0], "with": f,
            "moves": [{"player": starter["name"], "from_slot": slot, "to_slot": f.get("slot")},
                      {"player": f["name"], "from_slot": f.get("slot"), "to_slot": slot}],
            "act_by": act_by,
        }
    return best


MAX_CLAIMS = 3
# What a claim has to add to the plan's expected points to be its first step:
# it costs a roster spot (and, under rolling waivers, the place in the order).
CLAIM_MARGIN = 0.5


def _claim_options(starter: dict, free_agents: list[dict], best: float, needs_drop: bool,
                   taken: frozenset = frozenset(), check: datetime | None = None,
                   fallback: float | None = None) -> list[dict]:
    """Players on waivers worth a claim for his slot: a claim on each lands
    before his own kickoff and before the starter's, and he would beat every
    replacement the planner can move (``best`` points) -- or, when he is still
    unlocked at the starter's inactives, the fallback "wait" has
    (``fallback`` points; None: there is none).

    The planner's options are bench players and instant adds, which can wait
    for the inactives. Early in the week nearly every unrostered player is
    locked on waivers until the waiver-day run, and under daily waivers every
    add on the day before a run is a claim: Monday of week 16 2026, planning
    the week-17 final around Mike Evans (Q), the best fallback was on waivers
    until Wednesday's run -- and the plan showed no free agent at all. A claim
    is not a move for the inactives: it costs the roster spot when it
    processes, and it can lose. ``role`` says what the claimed player would
    be: ``fallback`` when he could still take the slot once the starter's
    list is out (``check``), ``starter`` when he locks before that and would
    have to start outright. `_weigh_claims` prices each.
    """
    kick = _kick(starter)
    rows = []
    for f in free_agents:
        claim = f.get("claim")
        points = float(f.get("projected_points") or 0.0)
        lands = parse_kickoff((claim or {}).get("processes_at"))
        if not claim or lands is None or f.get("player_id") in taken \
                or not slot_accepts(starter.get("slot"), f.get("position")) \
                or (kick is not None and lands >= kick - ACTION_MARGIN):
            continue
        his_kick = _kick(f)
        unlocked = bool(check is None or his_kick is None or his_kick - ACTION_MARGIN > check)
        if points <= best and not (unlocked and (fallback is None or points > fallback)):
            continue
        rows.append({
            "player": f["name"], "player_id": f.get("player_id"), "position": f.get("position"),
            "team": f.get("team"), "projected_points": round(points, 1),
            "injury_status": f.get("injury_status"),
            "kickoff": _iso(his_kick), "kickoff_local": local_time(his_kick),
            "claim_processes_at": _iso(lands), "claim_processes_at_local": local_time(lands),
            "on_waivers_because": claim.get("reason"),
            "needs_drop": needs_drop,
            "unlocked_at_his_inactives": unlocked,
            "role": "fallback" if unlocked else "starter",
        })
    rows.sort(key=lambda r: -r["projected_points"])
    return rows


def _weigh_claims(claims: list[dict], starter: dict, bench: list[dict], *, keep_ev: float,
                  active_pts: float | None, p: float, certain: float, needs_drop: bool,
                  taken: frozenset, weeks_left: int | None) -> list[dict]:
    """``claims`` with what each is worth: ``expected_points`` of the plan if
    the claim goes through (he is the fallback at the inactives --
    `wait_points` -- or starts outright), ``gain`` over the recommendation
    without it (``certain``), and the drop it costs on a full roster. Best
    gain first, `MAX_CLAIMS` rows.

    Starting a claimed player outright is worth his points only when that
    beats keeping the starter by `SWAP_MARGIN`, as with any swap. It is all a
    player who locks before the inactives can do, and what one who projects
    above the starter's if-active points does as well (``role`` starter). A
    claim that needs a drop nobody can give is listed without a gain.
    """
    out = []
    for row in claims:
        row = dict(row)
        points = float(row["projected_points"])
        outright = round(points, 1) if points > keep_ev + SWAP_MARGIN else None
        value: float | None = outright
        if row["role"] == "fallback":
            value = wait_points(keep_ev, active_pts, p, points)
            if outright is not None and outright > value:
                value, row["role"] = outright, "starter"
        if needs_drop:
            lands = parse_kickoff(row["claim_processes_at"])
            drop = _pick_drop(bench, {starter.get("player_id")} | taken, lands or _now(),
                              points, weeks_left, starter.get("slot"))
            row["drop"] = drop["name"] if drop else None
            row["drop_id"] = drop.get("player_id") if drop else None
            if drop is None:
                value = None  # nobody to drop for him: the claim cannot be made
        if value is not None:
            row["expected_points"] = value
            row["gain"] = round(value - certain, 1)
        out.append(row)
    out.sort(key=lambda r: (-float(r.get("gain", float("-inf"))), -r["projected_points"]))
    return out[:MAX_CLAIMS]


def plan_starter(starter: dict, starters: list[dict], bench: list[dict],
                 free_agents: list[dict], open_spots: int | None,
                 now: datetime, *, taken: frozenset = frozenset(),
                 weeks_left: int | None = None) -> dict | None:
    """The contingency for one starter, or None when he is not at risk (or
    his game has started). ``taken``: ids of players another starter's plan
    already starts or drops."""
    reasons = risk_reasons(starter)
    if not reasons or starter.get("locked"):
        return None
    kick = _kick(starter)
    inactives = kick - INACTIVES_LEAD if kick else None
    check = inactives + CHECK_AFTER if inactives else None
    if check is not None and check < now:
        check = now  # the list should be out: look now
    expected, active_pts, p, basis, expected_basis = _valuation(starter)

    pool = ([{**b, "source": "bench"} for b in bench if float(b.get("projected_points") or 0) > 0]
            + [{**f, "source": "free_agent"} for f in free_agents
               if float(f.get("projected_points") or 0) > 0 and not f.get("claim")])
    needs_drop = open_spots is not None and open_spots <= 0
    viable = _viable(starter, starters, pool, bench, needs_drop, check, now, taken, weeks_left)

    keep_ev = expected
    swap = viable[0] if viable else None
    fallbacks = [(v, r) for v, r in viable if r["unlocked_at_his_inactives"]]
    wait = fallbacks[0] if fallbacks else None
    # A fallback the current seating rules out (he sits in WR, the only
    # player still unlocked at his inactives is a back) may be one slot
    # swap with an earlier starter away: move him into the flex before that
    # starter locks, and the back can take his seat after the inactives.
    rearrange = None
    if (starter.get("gameday_status") or "").lower() != "inactive":
        rearrange = _rearrangement(starter, starters, pool, bench, needs_drop, check, now,
                                   wait[0] if wait else None, taken, weeks_left)
        if rearrange is not None:
            wait = rearrange["fallback"]
    wait_ev = wait_points(keep_ev, active_pts, p, wait[0]) if wait else None
    claims = _claim_options(starter, free_agents, max((v for v, _ in viable), default=0.0),
                            needs_drop, taken, check, wait[0] if wait else None)
    # The deadline: the earliest lock among the best still-unlocked options.
    top = max((v for v, _ in viable), default=0.0)
    best_band = [r for v, r in viable if v >= top - BEST_BAND]
    locks = [parse_kickoff(r["locks_at"]) for r in best_band if r["locks_at"]]
    band_deadline = min((t for t in locks if t is not None), default=None)
    # Whose lock that is: often not the top option's.
    band_first = next((r["player"] for r in best_band
                       if band_deadline and r["locks_at"] == _iso(band_deadline)), None)

    rearrange_step = None
    if rearrange is not None and wait is not None:
        mate = rearrange["with"]
        rearrange_step = {
            "moves": rearrange["moves"], "with": mate["name"],
            "act_by": _iso(rearrange["act_by"]), "act_by_local": local_time(rearrange["act_by"]),
            "unlocks_fallback": wait[1]["player"],
            "summary": (f"move {starter['name']} to {mate.get('slot')} and {mate['name']} to "
                        f"{starter.get('slot')} before {_fmt(rearrange['act_by'])} -- keeps "
                        f"{wait[1]['player']} as the fallback at his inactives"),
        }

    plan: dict[str, Any] = {
        "player": starter["name"], "player_id": starter.get("player_id"),
        "slot": starter.get("slot"), "position": starter.get("position"), "team": starter.get("team"),
        "injury_status": starter.get("injury_status"),
        "practice_pattern": starter.get("practice_pattern"),
        "gameday_status": starter.get("gameday_status"),
        "risk_reasons": reasons,
        "kickoff": _iso(kick), "kickoff_local": local_time(kick),
        "inactives_expected": _iso(inactives), "inactives_expected_local": local_time(inactives),
        "expected_points": expected,
        "expected_points_basis": expected_basis,
        "if_active_points": active_pts,
        "play_probability": p, "play_probability_basis": basis,
        "replacements": [r for _, r in viable[:MAX_REPLACEMENTS]],
        **({"drop_note": "roster full: a free-agent add costs the named bench player ("
                         + ("least missed by the remaining lineups" if weeks_left is not None and weeks_left <= SHORT_HORIZON
                            else "lowest market value") + ", unlocked, not Out)"}
           if needs_drop and any(r["source"] == "free_agent" for _, r in viable[:MAX_REPLACEMENTS])
           else {}),
        "options": {
            "keep": {"expected_points": keep_ev},
            "swap": ({"player": swap[1]["player"], "expected_points": round(swap[0], 1),
                      "act_by": swap[1]["locks_at"], "act_by_local": swap[1]["locks_at_local"]}
                     if swap else None),
            "wait": ({"fallback": wait[1]["player"], "expected_points": wait_ev,
                      "check_at": _iso(check), "check_at_local": local_time(check),
                      "fallback_locks_at_local": wait[1]["locks_at_local"],
                      # Only after a slot swap: as seated, no such fallback.
                      **({"requires_rearrange": True, "rearrange": rearrange_step["summary"]}
                         if rearrange_step else {})}
                     if wait else None),
        },
    }
    if wait:
        plan["_fallback"] = wait[1]  # for `_allocate`; may not be in `replacements`
    name = starter["name"]
    poss = f"{name}'" if name.endswith("s") else f"{name}'s"
    if (starter.get("gameday_status") or "").lower() == "inactive":
        if swap:
            rec, deadline = "swap_now", parse_kickoff(swap[1]["locks_at"])
            why = f"{name} is officially inactive: start {swap[1]['player']} ({swap[0]:.1f})"
        else:
            rec, deadline = "no_alternative", None
            why = f"{name} is officially inactive and no eligible replacement is still unlocked"
    elif not swap:
        rec, deadline = "no_alternative", None
        why = f"no eligible bench player or instant-add free agent is still unlocked for {poss} slot"
    elif wait and wait_ev is not None and wait_ev >= max(keep_ev, swap[0]):
        rec, deadline = "wait", parse_kickoff(wait[1]["locks_at"])
        why = (f"wait for {poss} inactives (~{_fmt(inactives)}): if he is out, start "
               f"{wait[1]['player']} ({wait[0]:.1f}, locks {_fmt(deadline)}) -- "
               f"{wait_ev:.1f} expected vs keep {keep_ev:.1f} / swap {swap[0]:.1f}")
        if wait[1]["source"] == "free_agent":
            add_by = parse_kickoff(wait[1].get("add_by"))
            why += ("; he is a free agent: add him"
                    + (f", dropping {wait[1]['drop']}" if wait[1].get("drop") else "")
                    + (f", before {_fmt(add_by)}, when {wait[1]['drop']} locks" if add_by else ""))
            if add_by is not None and (deadline is None or add_by < deadline):
                deadline = add_by
        if rearrange_step is not None and rearrange is not None:
            # The swap is the first step, and its lock the first deadline.
            plan["rearrange"] = rearrange_step
            why = f"{rearrange_step['summary']}; then {why}"
            act_by = rearrange["act_by"]
            if act_by is not None and (deadline is None or act_by < deadline):
                deadline = act_by
    elif swap[0] > keep_ev + SWAP_MARGIN:
        rec, deadline = "swap_now", parse_kickoff(swap[1]["locks_at"])
        why = (f"start {swap[1]['player']} ({swap[0]:.1f}) over {name} ({keep_ev:.1f} expected, "
               f"P(plays) {p:.0%}) before {_fmt(parse_kickoff(swap[1]['locks_at']))}"
               + (f" -- {poss} inactives (~{_fmt(inactives)}) come after every "
                  "replacement has locked" if not fallbacks else ""))
    else:
        rec, deadline = "keep", band_deadline
        close = swap[0] > keep_ev
        why = (f"keep {name} ({keep_ev:.1f} expected, {active_pts or keep_ev:.1f} if active, "
               f"P(plays) {p:.0%}) over {swap[1]['player']} ({swap[0]:.1f})"
               + (" -- a coin flip" if close else "")
               + (f"; {band_first} locks {_fmt(band_deadline)}"
                  + (f", before his inactives (~{_fmt(inactives)})" if not fallbacks else "")
                  if band_deadline else ""))
        if close:
            plan["close_call"] = True
    if rec != "wait" and band_deadline and (deadline is None or band_deadline < deadline):
        deadline = band_deadline
    plan["options"]["claim"] = None
    if claims and (starter.get("gameday_status") or "").lower() != "inactive":
        # What the recommendation is worth without a claim, to weigh one against.
        certain = {"wait": wait_ev, "swap_now": swap[0] if swap else None}.get(rec)
        claims = _weigh_claims(claims, starter, bench, keep_ev=keep_ev, active_pts=active_pts,
                               p=p, certain=round(certain if certain is not None else keep_ev, 1),
                               needs_drop=needs_drop, taken=taken, weeks_left=weeks_left)
        plan["waiver_claims"] = claims
        plan["waiver_claims_note"] = (
            "on waivers, so none of the options above: a claim has to be entered before it "
            "processes, takes the roster spot then, and goes to a manager ahead of you in "
            "the waiver order if he claims too. expected_points is the plan if the claim goes "
            "through (role fallback: he replaces the starter when the inactives rule him out; "
            "role starter: he starts outright), gain what that adds to the recommendation")
        top_claim = claims[0]
        lands = parse_kickoff(top_claim["claim_processes_at"])
        if (top_claim.get("gain") or 0.0) >= CLAIM_MARGIN:
            use = (f"he is the fallback at {poss} inactives (~{_fmt(inactives)}; he locks "
                   f"{_fmt(parse_kickoff(top_claim['kickoff']))})"
                   if top_claim["role"] == "fallback" else f"start him over {name}")
            step = (f"claim {top_claim['player']} ({top_claim['projected_points']:.1f}) before "
                    f"{_fmt(lands)}"
                    + (f", dropping {top_claim['drop']}" if top_claim.get("drop") else "")
                    + f": if it goes through, {use} -- {top_claim['expected_points']:.1f} "
                    f"expected vs {top_claim['expected_points'] - top_claim['gain']:.1f} without")
            plan["options"]["claim"] = {
                "player": top_claim["player"], "player_id": top_claim.get("player_id"),
                "role": top_claim["role"], "expected_points": top_claim["expected_points"],
                "gain": top_claim["gain"],
                "enter_by": top_claim["claim_processes_at"],
                "enter_by_local": top_claim["claim_processes_at_local"],
                **({"drop": top_claim.get("drop"), "drop_id": top_claim.get("drop_id")}
                   if needs_drop else {}),
            }
            # The first step, with the recommendation as what to do if the
            # claim loses; entering it is the first deadline.
            plan["claim"] = {**plan["options"]["claim"], "otherwise": rec, "summary": step}
            why = f"{step}; if it does not: {why}"
            if lands is not None and (deadline is None or lands < deadline):
                deadline = lands
        else:
            why += (f"; on waivers: {top_claim['player']} ({top_claim['projected_points']:.1f}) -- a "
                    f"claim processes {_fmt(lands)}, before {poss} kickoff"
                    + (", but the bench has nobody to drop for him"
                       if needs_drop and not top_claim.get("drop") else ""))
    plan.update({
        "recommendation": rec,
        # With "wait": when to look (his list is out), before the fallback locks.
        **({"check_at": _iso(check), "check_at_local": local_time(check)} if rec == "wait" else {}),
        "decision_deadline": _iso(deadline), "decision_deadline_local": local_time(deadline),
        "summary": why,
    })
    return plan


def _committed(plan: dict) -> set:
    """Ids the plan's recommendation starts or drops."""
    options = plan["options"]
    name = {"swap_now": (options.get("swap") or {}).get("player"),
            "wait": (options.get("wait") or {}).get("fallback")}.get(plan["recommendation"])
    row = plan.get("_fallback") if plan["recommendation"] == "wait" else None
    row = row or next((r for r in plan["replacements"] if r["player"] == name), None)
    claim = plan.get("claim") or {}
    return {i for i in ((row or {}).get("player_id"), (row or {}).get("drop_id"),
                        claim.get("player_id"), claim.get("drop_id")) if i}


def _allocate(starters: list[dict], bench: list[dict], free_agents: list[dict],
              open_spots: int | None, now: datetime, weeks_left: int | None) -> list[dict]:
    """One plan per at-risk starter, no two of them using the same player:
    the starter who gains most from his best option chooses first."""
    def plan(s, taken=frozenset()):
        return plan_starter(s, starters, bench, free_agents, open_spots, now,
                            taken=taken, weeks_left=weeks_left)

    def gain(p):
        o = p["options"]
        best = max(((o[k] or {}).get("expected_points") or 0.0) for k in ("swap", "wait"))
        return best - o["keep"]["expected_points"]

    first = [(s, p) for s in starters if (p := plan(s))]
    first.sort(key=lambda sp: -gain(sp[1]))
    taken: frozenset = frozenset()
    out = []
    for s, p in first:
        if taken:
            p = plan(s, taken) or p
        taken |= _committed(p)
        p.pop("_fallback", None)
        out.append(p)
    return out


def _start_first(starters: list[dict], bench: list[dict], plans: list[dict],
                 now: datetime) -> list[dict]:
    """At-risk bench players to start until their inactives are out.

    A starter who kicks off after an at-risk bench player's inactives can still
    replace him then, so benching the latter beforehand gives the option away:
    Burrow (Q, Saturday) behind Cam Ward (Sunday), week 16 2026, was benched
    outright though "Burrow if active, else Ward" was worth three points more.
    """
    from .projections import availability
    used = {i for p in plans for i in _committed(p)}
    planned = {p["player_id"] for p in plans if p["recommendation"] != "keep"}
    options = []
    for b in bench:
        if b.get("player_id") in used or not risk_reasons(b) or not _usable(b, now) \
                or (b.get("gameday_status") or "").lower() == "inactive" \
                or availability(b.get("injury_status")) == "out":
            continue
        kick = _kick(b)
        if kick is None:
            continue
        expected, active, p, basis, _ = _valuation(b)
        check = max(now, kick - INACTIVES_LEAD + CHECK_AFTER)
        for s in starters:
            s_kick = _kick(s)
            if s_kick is None or not _usable(s, check) or s.get("player_id") in planned \
                    or not slot_accepts(s.get("slot"), b.get("position")):
                continue
            points = float(s.get("projected_points") or 0.0)
            value = wait_points(expected, active, p, points)
            if active is None or active <= points or value - points < START_FIRST_MARGIN:
                continue
            options.append((value - points, b, s, {
                "start": b["name"], "player_id": b.get("player_id"), "slot": s.get("slot"),
                "else_start": s["name"], "expected_points": value,
                "else_points": round(points, 1), "gain": round(value - points, 1),
                "if_active_points": active, "play_probability": p, "play_probability_basis": basis,
                "check_at": _iso(check), "check_at_local": local_time(check),
                "decision_deadline": _iso(kick), "decision_deadline_local": local_time(kick),
                "summary": (f"start {b['name']} in {s.get('slot')} until the inactives "
                            f"(~{_fmt(kick - INACTIVES_LEAD)}): active, he plays ({active:.1f}); out, "
                            f"start {s['name']} ({points:.1f}, locks {_fmt(s_kick)}) before "
                            f"{_fmt(kick)} -- {value:.1f} expected vs {points:.1f}"),
            }))
    options.sort(key=lambda o: -o[0])
    out: list[dict] = []
    seen: set = set()
    for _, b, s, row in options:
        if b["name"] in seen or s["name"] in seen:
            continue
        seen |= {b["name"], s["name"]}
        out.append(row)
    return out


def plan_contingencies(starters: list[dict], bench: list[dict],
                       free_agents: list[dict] | None = None, *,
                       open_spots: int | None = None, now: datetime | None = None,
                       free_agents_note: str | None = None,
                       weeks_left: int | None = None) -> dict:
    """The late-game risk block: one plan per at-risk, unlocked starter.

    ``starters`` / ``bench`` / ``free_agents``: ``{name, player_id, position,
    team, slot (starters), projected_points, kickoff, locked, injury_status,
    practice_status, practice_pattern, news_flags, gameday_status}``.
    ``open_spots``: free roster spots (None: unknown, no drop named).
    ``weeks_left``: fantasy weeks left, this one included (see `_pick_drop`).
    """
    now = now or _now()
    plans = _allocate(starters, bench, free_agents or [], open_spots, now, weeks_left)
    start_first = _start_first(starters, bench, plans, now)
    plans.sort(key=lambda p: p["decision_deadline"] or "9999")
    deadlines = [p["decision_deadline"] for p in plans + start_first if p["decision_deadline"]]
    first = parse_kickoff(min(deadlines)) if deadlines else None
    return {
        "as_of": _iso(now), "as_of_local": local_time(now), "timezone": str(LOCAL_TZ),
        "at_risk": plans,
        # At-risk bench players worth starting until their inactives are out,
        # because the starter preferred to them kicks off later.
        "start_first": start_first,
        "earliest_deadline": _iso(first), "earliest_deadline_local": local_time(first),
        "free_agents_checked": free_agents is not None,
        **({"free_agents_note": free_agents_note} if free_agents_note else {}),
        "summary": ("; ".join(p["summary"] for p in plans + start_first) if plans or start_first
                    else "No starter with an availability question."),
        "method": ("inactives come ~90 min before each kickoff; a replacement locks at its own "
                   "kickoff. keep = his expected points; swap = the replacement's; wait = his "
                   "expected points plus a still-unlocked fallback's in the share of weeks he "
                   "sits (1 - expected / if-active points). claim = the same with a player on "
                   "waivers, if the claim goes through: the first step when it adds "
                   f"{CLAIM_MARGIN} points or more, the recommendation is what is left if it loses."),
    }


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def _lock_fields(team: str | None, games: dict, now: datetime) -> dict:
    lock = game_lock(games.get(normalize_team(team) or ""), now)
    return {"kickoff": lock["kickoff"], "locked": lock["locked"]}


def from_projection(p: dict, inp: dict | None, games: dict, now: datetime,
                    slot: str | None = None) -> dict:
    """A `project_players` row (and its input) in the planner's shape."""
    inj = (inp or {}).get("injury") or {}
    # The week's report is on the input for every player, but on its injury
    # (and so on the projection row) only for a designated one: a DNP week
    # with no designation (Diggs, week 9 2026) reached the planner as no
    # practice at all, and the briefing called him safe while
    # `get_lineup_contingencies` flagged him.
    practice = (inp or {}).get("practice") or {}
    row = {
        "name": p.get("player") or p.get("name"), "player_id": (inp or {}).get("player_id")
        or p.get("player_id"),
        "position": p.get("position"), "team": p.get("team"),
        "projected_points": p.get("projected_points") or p.get("mean") or 0.0,
        "injury_status": p.get("injury_status") or inj.get("status"),
        "practice_status": p.get("practice_status") or inj.get("practice_status")
        or practice.get("latest"),
        "practice_pattern": p.get("practice_pattern") or inj.get("practice_pattern")
        or practice.get("pattern"),
        "practice_note": practice.get("note"),
        "no_designation_on_final": no_designation_on_final(practice),
        "news_flags": p.get("news_flags") or [],
        "gameday_status": p.get("gameday_status"),
        **_lock_fields(p.get("team"), games, now),
    }
    if slot is not None:
        row["slot"] = slot
    return row


def from_analysis(a: dict, slot: str | None = None) -> dict:
    """A `PlayerAnalysis.to_dict()` row in the planner's shape."""
    row = {
        "name": a.get("player_name"), "player_id": a.get("player_id") or None,
        "position": a.get("position"), "team": a.get("team"),
        "projected_points": a.get("projected_points") or 0.0,
        "injury_status": a.get("injury_status"),
        "practice_status": a.get("practice_status"),
        "practice_pattern": a.get("practice_pattern"),
        "practice_note": a.get("practice_note"),
        "no_designation_on_final": bool(a.get("no_designation_on_final")),
        "news_flags": a.get("news_flags") or [],
        "gameday_status": a.get("gameday_status"),
        "kickoff": a.get("kickoff"), "locked": bool(a.get("locked")),
    }
    if slot is not None:
        row["slot"] = slot
    return row


def open_roster_spots(league: dict, mine: dict) -> int | None:
    """Free active-roster spots (reserve and taxi do not count)."""
    positions = (league or {}).get("roster_positions") or []
    size = sum(1 for s in positions if str(s).upper() not in ("IR", "TAXI"))
    if not size:
        return None
    unavailable = {str(p) for p in (mine.get("reserve") or [])} | {str(p) for p in (mine.get("taxi") or [])}
    active = sum(1 for p in (mine.get("players") or []) if p and str(p) not in unavailable)
    return max(0, size - active)


FREE_AGENT_LIMIT = 6
FREE_AGENT_BUDGET_SECONDS = 20.0


async def free_agent_options(league: dict, rosters: list[dict], db, season: int, week: int,
                             positions: list[str], now: datetime | None = None,
                             limit: int = FREE_AGENT_LIMIT) -> list[dict]:
    """The best unrostered players at ``positions`` this week, in the
    planner's shape (projected in the league's scoring): the instant-add free
    agents, and -- with a ``claim`` entry -- the players on waivers whose claim
    lands before their kickoff (`waiver_rules` decides which is which). The
    planner only moves the former; the latter it lists (`_claim_options`)."""
    from . import sleeper_tools, status_carryover
    from .player_pool import playing_options
    from .projections import project_players
    from .scoring import league_scoring
    from .waiver_rules import latest_drops
    from .waiver_target_tools import _is_claimable, _to_projection_input

    now = now or _now()
    wanted = sorted({p.upper() for p in positions if p})
    if not wanted or db is None:
        return []
    taken: set[str] = set()
    for roster in rosters or []:
        for key in ("players", "reserve", "taxi"):
            taken.update(str(p) for p in (roster.get(key) or []))
    opponents: dict[str, str] = {}
    for team, opp in (db.get_week_opponents(season, week) or {}).items():
        canon_team, canon_opp = normalize_team(team), normalize_team(opp)
        if canon_team and canon_opp:
            opponents[canon_team] = canon_opp
    rows = db.get_athletes_by_positions(wanted)
    pool_rows = playing_options([r for r in rows if r["id"] not in taken and _is_claimable(r)],
                                reference=rows)
    injury_index = status_carryover.injury_index(db, season=season, week=week)
    inputs = [p for r in pool_rows if (p := _to_projection_input(r, opponents, injury_index))]
    if not inputs:
        return []
    games = week_games(db, season, week)
    previous = week_games(db, season, week - 1) if week > 1 else {}
    proj, *tx = await asyncio.gather(
        project_players(inputs, scoring=league_scoring(league),
                        num_teams=int(league.get("total_rosters") or 12), season=season, week=week),
        *(sleeper_tools.get_transactions(str(league.get("league_id")), week=wk)
          for wk in sorted({week, max(1, week - 1)})),
        return_exceptions=True,
    )
    if isinstance(proj, BaseException):
        raise proj
    dropped: dict = {}
    for resp in tx:
        if isinstance(resp, BaseException):
            continue
        for pid, when in latest_drops((resp or {}).get("transactions")).items():
            if pid not in dropped or when > dropped[pid]:
                dropped[pid] = when
    return free_agent_rows((proj or {}).get("projections") or [], inputs, games, previous,
                           dropped, league, now, limit)


def free_agent_rows(projections: list[dict], inputs: list[dict], games: dict, previous: dict,
                    dropped: dict, league: dict, now: datetime,
                    limit: int = FREE_AGENT_LIMIT) -> list[dict]:
    """Projected free agents in the planner's shape, the best ``limit`` per
    position of each kind: instant adds, and -- with a ``claim`` entry --
    players on waivers whose claim lands before their kickoff. ``previous``
    are last week's games and ``dropped`` the latest drop per player id, which
    is what `waiver_status` times an add by."""
    from .waiver_rules import waiver_status

    by_key = {(i["name"], i["team"]): i for i in inputs}
    out: dict[tuple[str, str], list[dict]] = {}
    for p in projections:
        inp = by_key.get((p.get("player"), p.get("team")))
        row = from_projection(p, inp, games, now)
        timing = waiver_status(
            league, kickoff=parse_kickoff(row["kickoff"]),
            previous_kickoff=parse_kickoff((previous.get(row["team"]) or {}).get("kickoff")),
            dropped_at=dropped.get(str(row["player_id"])), now=now)
        if timing.get("instant_add"):
            kind = "instant"
        elif timing.get("in_time_for_kickoff") is True and timing.get("claim_processes_at"):
            kind = "claim"
            row["claim"] = {"processes_at": timing["claim_processes_at"],
                            "processes_at_local": timing.get("claim_processes_at_local"),
                            "reason": timing.get("reason")}
        else:
            continue
        out.setdefault((kind, row["position"]), []).append(row)
    best = []
    for rows_ in out.values():
        rows_.sort(key=lambda r: -float(r["projected_points"] or 0.0))
        best.extend(rows_[:limit])
    return best


def needed_positions(starters: list[dict]) -> list[str]:
    """Positions that could take an at-risk starter's slot (flex slots:
    everything they accept), for the free-agent read."""
    from .lineup_slots import SLOT_ELIGIBILITY
    wanted: set[str] = set()
    for s in starters:
        if s.get("locked") or not risk_reasons(s):
            continue
        allowed = SLOT_ELIGIBILITY.get(normalize_slot(s.get("slot")))
        wanted |= set(allowed) if allowed else {str(s.get("position") or "").upper()}
    return sorted(p for p in wanted if p)


def attach_news(starters: list[dict], db, week: int | None = None) -> list[dict]:
    """Starters with their availability news flags filled in where the row
    came without them (`analyze_lineup` rows carry none; `project_players`
    rows do): the same index the projections read (`news_signals.index_for`
    over the injury blurbs and the stored news items).

    ``week`` is the game week planned. For a later one than the current week
    the game flags are left out, as the projections leave them out
    (`news_signals.for_week`): a `project_players` row for week 17 comes
    without "ruled out for Sunday's game" of week 16, and filling it back in
    here put Mike Evans at P(plays) 0 for the week-17 final (Monday of week
    16, 2026).
    """
    from . import news_signals
    rows = list(db.get_all_current_injuries() or []) if hasattr(db, "get_all_current_injuries") else []
    index = news_signals.index_for(db, rows)
    if not index:
        return starters
    current = news_signals.current_week(db) if week else None
    out = []
    for s in starters:
        if not s.get("news_flags") and (s.get("gameday_status") or "").lower() != "active":
            flags = news_signals.for_week(
                news_signals.signals_for(index, s.get("name"), s.get("team")), week, current)
            if flags:
                s = {**s, "news_flags": flags}
        out.append(s)
    return out


async def build_block(starters: list[dict], bench: list[dict], *, league: dict | None,
                      rosters: list[dict] | None, mine: dict | None, db, season: int | None,
                      week: int | None, now: datetime | None = None,
                      budget: float = FREE_AGENT_BUDGET_SECONDS,
                      free_agents: list[dict] | None = None) -> dict:
    """`plan_contingencies` with the free agents read (bounded) when a starter
    is at risk -- or handed in as ``free_agents`` by a caller that has
    projected the pool already (`free_agent_rows`). Never raises."""
    now = now or _now()
    note = None
    if db is not None and any(not s.get("news_flags") for s in starters):
        try:
            starters = await asyncio.to_thread(attach_news, starters, db, week)
            bench = await asyncio.to_thread(attach_news, bench, db, week)
        except Exception as e:  # news is additive
            logger.debug(f"[late_risk] news flags unavailable: {e}")
    positions = needed_positions(starters)
    open_spots = open_roster_spots(league or {}, mine or {}) if league and mine else None
    if not positions:
        free_agents = None
    elif free_agents is None and league and rosters is not None and season and week:
        try:
            free_agents = await asyncio.wait_for(
                free_agent_options(league, rosters, db, int(season), int(week), positions, now),
                budget)
        except TimeoutError:
            note = "free agents not read in time: bench players only"
        except Exception as e:
            logger.warning(f"[late_risk] free agents unavailable: {e}")
            note = f"free agents unavailable ({e}): bench players only"
    weeks_left = None
    if league and week:
        from .ros import playoff_window
        weeks_left = max(1, playoff_window(league.get("settings"))[1] - int(week) + 1)
    if free_agents and open_spots is not None and open_spots <= 0:
        if weeks_left is not None and weeks_left <= SHORT_HORIZON and season and week:
            bench = await _with_losses(starters, bench, league or {}, int(season), int(week), db)
        else:
            bench = await _with_values(bench, league or {}, db)
    try:
        return plan_contingencies(starters, bench, free_agents, open_spots=open_spots, now=now,
                                  free_agents_note=note, weeks_left=weeks_left)
    except Exception as e:  # additive: never sink the briefing
        logger.warning(f"[late_risk] planner failed: {e}")
        return {"at_risk": [], "error": str(e)}


async def _with_losses(starters: list[dict], bench: list[dict], league: dict, season: int,
                       week: int, db) -> list[dict]:
    """Bench rows with ``lineup_loss``, the points the remaining lineups lose
    without each, as `get_waiver_targets` ranks its drops near the season's
    end. Unchanged when the rest-of-season projections are unavailable."""
    try:
        from .roster_needs import lineup_slots
        from .waiver_target_tools import _attach_ros, _droppable
        rows = [dict(p) for p in (*starters, *bench)]
        if not await asyncio.wait_for(_attach_ros(rows, league, season, week, db), 8.0):
            return bench
        ranked = _droppable(rows, lineup_slots(league.get("roster_positions")), set(), 1)
        loss = {r.get("player_id"): r.get("lineup_loss") for r in ranked}
        # Not in the ranking: he starts in the best lineup, never the cheap drop.
        return [{**b, "lineup_loss": loss.get(b.get("player_id"), float(b.get("projected_points") or 0.0))}
                for b in bench]
    except Exception as e:
        logger.debug(f"[late_risk] lineup losses unavailable for the drop: {e}")
        return bench


async def _with_values(bench: list[dict], league: dict, db) -> list[dict]:
    """Bench rows with their market value (for the drop an add costs), as
    `get_waiver_targets` prices them. Unchanged when values are unavailable."""
    try:
        from .player_values import get_values_service
        from .trade_analyzer_tools import league_format_from_settings
        service = get_values_service(db)
        fmt = league_format_from_settings(league)
        values = await asyncio.wait_for(service.get_values(
            fmt["ppr"], fmt["num_qbs"], fmt["num_teams"], fmt["is_dynasty"]), 8.0)
        model = fmt.get("scoring_model")
        out = []
        for b in bench:
            hit = service.lookup(values, player_id=b.get("player_id"), name=b.get("name"),
                                 position=b.get("position"))
            mult = model.value_multiplier(b.get("position")) if model is not None else 1.0
            value = round(float(hit["value"]) * mult) if hit and hit.get("value") is not None else None
            out.append({**b, "value": value})
        return out
    except Exception as e:
        logger.debug(f"[late_risk] values unavailable for the drop: {e}")
        return bench
