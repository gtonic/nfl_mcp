"""One-call weekly briefing for a single fantasy roster.

Answering "how should I line up this week" otherwise means chaining six calls by
hand — rosters, matchups, league settings, schedule, weather, projections — and
then joining them, which is where week boundaries and team-code variants slip
in. This module does that join once, server-side, against the canonical
sources.

It composes existing tools rather than reimplementing them: projections come
from ``projections``, the optimal lineup from ``win_probability``, the injury
delta from the recorded ``injury_history`` timeline.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import add_now, status_carryover
from .database import get_shared_db
from .errors import create_success_response
from .game_clock import progress_of, settle, week_games
from .injury_match import (
    build_injury_index,  # noqa: F401  (re-exported: tests and callers import it from here)
    carry_window,
    designation_cleared_by,
    final_report_for,
    find_report,
    misses_this_week,
    report_ids_for,
    resolve_injury,
    sleeper_injury_status,
    status_news,
)
from .ir_audit import audit_roster
from .lineup_slots import starting_slot_list, starting_slots
from .opponent_lineup import assess_opponent_lineup, explain, merge_locked_starters
from .practice_reports import lookup_practice, practice_fields
from .projection_store import log_projections, signals_of
from .scoring import league_scoring
from .sleeper_tools import find_roster  # also re-exported for older importers
from .teamless import teamless_rostered
from .teams import normalize_team
from .week_context import (
    BYE,
    bye_check,
    current_season_week,
    week_opponents,
    week_schedule,
)

logger = logging.getLogger(__name__)

# Sleeper slot names that hold a projectable player. Defenses are priced off
# the opponent's implied total, so they belong in the optimized lineup rather
# than in a separate "not projected" list.
# Slot names are the canonical ones from `lineup_slots` (SUPERFLEX, DST).
# IDP slots stay in the list: a locked IDP starter must take his own slot out
# of the search, not an unrelated one (an empty IDP seat is simply not shown).
_PROJECTABLE = {"QB", "RB", "WR", "TE", "FLEX", "SUPERFLEX", "K",
                "WRRB_FLEX", "REC_FLEX", "DST", "DL", "LB", "DB", "IDP_FLEX"}


def _scoring_ppr(league: dict) -> float:
    """Sleeper's per-reception value, defaulting to full PPR when unreadable."""
    rec: Any = ((league or {}).get("scoring_settings") or {}).get("rec")
    try:
        return float(rec)
    except (TypeError, ValueError):
        return 1.0


def _scoring_label(league: dict) -> str:
    """Sleeper's per-reception value as a scoring label (for the report)."""
    rec = _scoring_ppr(league)
    if rec >= 0.75:
        return "ppr"
    if rec >= 0.25:
        return "half_ppr"
    return "standard"


def _slots_from_positions(roster_positions: list[str] | None) -> dict[str, int]:
    """Count starting slots, ignoring bench/IR/taxi.

    Restricted flexes keep their own names: a WRRB_FLEX takes no TE and a
    REC_FLEX no RB, so folding them into FLEX started players the league won't.
    """
    return starting_slots(roster_positions)


def _status_moves(changes: list[dict]) -> list[dict]:
    """Keep the history rows that are news: a status that actually moved.

    The timeline also records a new injury type under an unchanged status
    ("Active -> Active") and a first sighting of every healthy player when the
    feed is first crawled. Both are true but neither is a move, and together
    they buried Daniels' downgrade under forty lines of noise.
    """
    return [
        c for c in changes
        if c.get("injury_status") != c.get("previous_status")
        and not (c.get("previous_status") is None and c.get("injury_status") == "Active")
    ]


# Beyond this the injury picture can have moved without us knowing. Kept tight
# because the number that matters is gameday: designations flip in the last
# hours before kickoff, and the prefetch runs on a 15-minute cycle when it runs
# at all.
STALE_INJURY_HOURS = 6.0
STALE_ATHLETES_HOURS = 36.0


def _staleness_warnings(freshness: dict[str, dict]) -> list[str]:
    """Plain-language warnings for feeds too old to base a lineup on."""
    warnings = []
    checks = (("injuries", STALE_INJURY_HOURS, "injury report"),
              ("athletes", STALE_ATHLETES_HOURS, "roster/player data"))
    for key, limit, label in checks:
        age = (freshness.get(key) or {}).get("age_hours")
        if age is None:
            warnings.append(
                f"No {label} cached at all — injury status is unknown, not clear."
            )
        elif age > limit:
            warnings.append(
                f"The {label} is {age:.0f}h old (limit {limit:.0f}h) — a status "
                "may have changed since. Refresh the prefetch before trusting a "
                "start/sit call."
            )
    return warnings


def _build_player(
    player_id: str,
    athletes: dict,
    opponents: dict[str, str],
    weather: dict[str, dict],
    usage: dict[str, dict],
    injury_index: dict[tuple[str, str], dict] | None = None,
    db=None,
    season: int | None = None,
    week: int | None = None,
) -> dict | None:
    """Projection input for one roster slot, or None if it is not projectable."""
    row = athletes.get(player_id)
    if not row:
        return None
    team = normalize_team(row["team_id"])
    position = row["position"]
    if not team or not position:
        return None
    # Team defenses have no name in the athlete rows; the id *is* the team
    # code, which is what a lineup should display.
    name = row.get("full_name") or (team if position in ("DEF", "DST") else None)
    if not name:
        return None
    opponent = opponents.get(team)
    if not opponent:
        return None  # bye week, or the schedule cache is cold for this team

    player = {
        "name": name,
        "position": position,
        "team": team,
        "opponent": opponent,
        "player_id": player_id,
    }
    # Without this the projection cannot apply `_injury_mult`, and a player on
    # IR who is parked on the active roster (rather than in Sleeper's reserve
    # slot) gets a full projection and wins a starting slot. Both feeds are
    # consulted, worst case wins — see `resolve_injury`.
    news = status_news(db, row, team)
    final = final_report_for(db, row, team, season=season, week=week)
    # Not `or {}`: an index without report rows is empty and still carries the
    # teams' status windows.
    index = injury_index if injury_index is not None else {}
    injury = resolve_injury(row, index, team, news, final)
    report_status = (find_report(row, index, team) or {}).get("injury_status")
    stale = designation_cleared_by(sleeper_injury_status(row),
                                   None if report_status == "Active" else report_status, final, news,
                                   carry_window(injury_index, team))
    if stale:
        player["designation_cleared"] = {"sleeper_status": sleeper_injury_status(row), "basis": stale}
    if injury:
        player["injury"] = {"status": injury["status"]}
        player["injury_detail"] = injury
    # This week's reported practice (official report or dated news note), or
    # nothing. Priced only on top of a designation — see
    # `projections.practice_adjusted_mult`.
    practice = lookup_practice(db, name, team, season=season, week=week)
    if practice:
        player["practice"] = practice
        if injury:
            player["injury"]["practice_status"] = practice["latest"]
            # The week's days: one DNP so far is priced apart from a DNP week.
            player["injury"]["practice_pattern"] = practice.get("pattern")
    if team in weather:
        player["weather"] = weather[team]
    snap = (usage.get(player_id) or {}).get("snap_share")
    if snap is not None:
        player["usage"] = {"snap_percentage": snap}
    return player




# Sleeper's regular season: the briefing does not roll past it.
LAST_REGULAR_WEEK = 18


def week_decided(mine: dict, athletes: dict, games: dict, my_matchup: dict | None,
                 opponent_matchup: dict | None) -> dict | None:
    """``{decided, final, points, opponent_points, outcome, summary}`` once
    this roster has no lineup decision left in the week, else None.

    Decided: at least one starter has kicked off and no active-roster player
    with a game this week is still to kick off (a player on bye has no game
    and decides nothing). ``final``: every starter of both lineups is done;
    ``outcome`` is then won / lost / tied, before that leading / trailing.
    """
    def progress(pid) -> float | None:
        team = normalize_team((athletes.get(str(pid)) or {}).get("team_id")) or ""
        game = games.get(team)
        return progress_of(game) if game else None

    reserve = {str(p) for p in (mine.get("reserve") or [])} | {str(p) for p in (mine.get("taxi") or [])}
    active = [progress(p) for p in (mine.get("players") or []) if str(p) not in reserve]
    playing = [p for p in active if p is not None]
    my_starters = [progress(p) for p in ((my_matchup or {}).get("starters") or []) if p and p != "0"]
    if not playing or any(p <= 0.0 for p in playing) or not any((p or 0.0) > 0.0 for p in my_starters):
        return None
    opp_starters = [progress(p) for p in ((opponent_matchup or {}).get("starters") or [])
                    if p and p != "0"]
    final = all(p is None or p >= 1.0 for p in my_starters + opp_starters)
    points = (my_matchup or {}).get("points")
    opp_points = (opponent_matchup or {}).get("points") if opponent_matchup else None
    outcome = None
    if points is not None and opp_points is not None:
        ahead = (points > opp_points) - (points < opp_points)
        outcome = (("won", "tied", "lost") if final else ("leading", "level", "trailing"))[1 - ahead]
    score = (f"{points} : {opp_points}" if outcome else "no opponent score") if points is not None else "no score yet"
    return {
        "decided": True, "final": final, "points": points, "opponent_points": opp_points,
        "outcome": outcome,
        "summary": f"{outcome or 'played'}, {score}" + ("" if final else ", games still running"),
    }


async def weather_by_team(season: int, week: int) -> dict[str, dict]:
    """``{team: weather}`` for the week's games; empty when unavailable."""
    from . import weather_tools
    weather: dict[str, dict] = {}
    try:
        forecast = await weather_tools.get_weather_forecast(season=season, week=week)
        for game in (forecast or {}).get("games") or []:
            entry = {
                "wind_mph": game.get("wind_mph") or 0.0,
                "precip_in": game.get("precip_in") or 0.0,
                "temp_f": game.get("temp_f"),
                "is_dome": bool(game.get("dome")),
            }
            for side in ("home", "away"):
                team = normalize_team(game.get(side))
                if team:
                    weather[team] = entry
    except Exception as e:  # weather is additive; never fail a caller on it
        logger.debug(f"weather unavailable: {e}")
    return weather


def _with_ids(candidates: list[dict], inputs: list[dict]) -> list[dict]:
    """Re-attach player ids, which the projection output drops."""
    by_name = {(p["name"], p["team"]): p["player_id"] for p in inputs}
    return [
        {**c, "player_id": by_name.get((c.get("name"), c.get("team")))}
        for c in candidates
    ]


async def _late_game_risk(recommended: list[dict], my_all: list[dict], my_proj: dict | None,
                          my_inputs: list[dict], games: dict, *, league: dict, rosters: list[dict],
                          mine: dict, db, season: int, week: int) -> dict:
    """The `late_risk` block for the recommended lineup. Never raises."""
    from . import late_risk
    try:
        now = late_risk._now()
        proj_rows = {(p.get("player"), p.get("team")): p for p in (my_proj or {}).get("projections") or []}
        inputs = {(i.get("name"), i.get("team")): i for i in my_inputs}
        rows = {}
        for c in my_all:
            key = (c.get("name"), c.get("team"))
            rows[c.get("name")] = late_risk.from_projection(
                proj_rows.get(key) or {**c, "player": c.get("name")}, inputs.get(key), games, now)
        starters = [{**rows[s["player"]], "slot": s["slot"]} for s in recommended if s.get("player") in rows]
        named = {s.get("player") for s in recommended}
        bench = [r for name, r in rows.items() if name not in named]
        return await late_risk.build_block(starters, bench, league=league, rosters=rosters, mine=mine,
                                           db=db, season=season, week=week, now=now)
    except Exception as e:  # additive
        logger.warning(f"late-game risk unavailable for the briefing: {e}")
        return {"at_risk": [], "error": str(e)}


def _mark_late_decisions(recommended: list[dict], changes: list[dict], block: dict) -> None:
    """Put the late-risk calls on the lineup rows they overrule, in place.

    The recommended lineup is a points optimum on today's report; a call to
    swap a starter news has ruled out, or to start an at-risk player until his
    inactives, used to stand only in its own block and contradict the lineup.
    """
    notes = {p["player"]: {"action": p["recommendation"], "by": p.get("decision_deadline_local"),
                           "summary": p["summary"]}
             for p in block.get("at_risk") or [] if p.get("recommendation") in ("swap_now", "wait")}
    for o in block.get("start_first") or []:
        notes[o["else_start"]] = {"action": "start_first", "start": o["start"],
                                  "by": o["decision_deadline_local"], "summary": o["summary"]}
    for row in recommended:
        if row.get("player") in notes:
            row["late_decision"] = notes[row["player"]]
    for row in changes:
        if row.get("start") in notes:
            row["late_decision"] = notes[row["start"]]


async def get_weekly_briefing(
    league_id: str,
    roster_id: int | None = None,
    user_id: str | None = None,
    week: int | None = None,
    season: int | None = None,
    risk_mode: str | None = "auto",
    roll_over: bool = True,
) -> dict:
    """Everything needed to set a lineup for one week, in a single call.

    ``risk_mode`` (auto | neutral | seek_variance | protect_floor) decides
    what the recommended lineup optimises; auto reads this week's P(win) and
    the season's playoff odds (see `risk_mode`).

    Besides the lineup, ``add_now`` lists free agents worth adding right now
    (``{moves: [{player, position, team, projected_points, gain, replaces,
    drop, deadline, deadline_local, deadline_reason}], error?}``): lineup
    upgrades from `get_waiver_targets` that are instant adds in time for
    kickoff. ``deadline`` is the earliest kickoff among the add, the starter
    he replaces and the suggested drop -- past it the swap is impossible.
    """
    from . import risk_mode as rm
    from . import sleeper_tools
    from .injury_service import STATUS_SEVERITY  # noqa: F401  (severity vocabulary)
    from .projections import project_players
    from .win_probability import get_win_probability_lineup

    try:
        risk_mode = rm.normalize_risk_mode(risk_mode)
    except ValueError as e:
        return create_success_response({"success": False, "error": str(e)})

    db = get_shared_db()

    # 1) Season / week. Never season 0: when the NFL state feed is down this
    #    falls back to the last good state, then the cached schedule, then the
    #    calendar, and says which one it used.
    week_source = "caller"
    # Only a week the caller did not name may roll over to the next one.
    week_defaulted = week is None
    if week is None or season is None:
        current = await current_season_week(db)
        week = week or current["week"]
        season = season or current["season"]
        week_source = current["source"]

    # 2) League settings drive scoring and slots; guessing them is how a
    #    half-PPR league silently gets full-PPR advice.
    #    League, rosters, the week's matchups and the weather do not depend on
    #    each other, so they are fetched together rather than one after another.
    weather_task = asyncio.create_task(weather_by_team(season, week))
    # Season playoff odds for risk_mode=auto: a cached Monte Carlo, started
    # now so it runs alongside the reads and projections below.
    odds_task = (asyncio.create_task(rm.season_odds(league_id, db=db))
                 if risk_mode == "auto" else None)
    try:
        league_resp, roster_state, matchups_resp = await asyncio.gather(
            sleeper_tools.get_league(league_id),
            sleeper_tools.load_rosters(league_id, "lineup"),
            sleeper_tools.get_matchups(league_id, week),
        )
    except BaseException:
        weather_task.cancel()
        if odds_task:
            odds_task.cancel()
        raise
    league = (league_resp or {}).get("league") or {}
    scoring = _scoring_label(league)
    # The projections get the league's exact per-reception value rather than the
    # three-way label, so a 0.6-PPR league is not quietly projected as 0.5 —
    # and, carried along with it, the league's full scoring_settings.
    scoring_exact = league_scoring(league)
    slots = _slots_from_positions(league.get("roster_positions"))
    num_teams = int(league.get("total_rosters") or 12)

    # 3) My roster and this week's opponent
    # A cached snapshot still answers "who is on my team"; it is flagged, not refused.
    rosters = roster_state["rosters"]
    mine, error = (None, roster_state["blocking_error"]) if roster_state["blocking_error"] \
        else find_roster(rosters, league_id, roster_id, user_id)
    if error:
        weather_task.cancel()
        if odds_task:
            odds_task.cancel()
        return create_success_response({"success": False, "error": error})
    assert mine is not None  # find_roster returns a roster whenever error is None
    roster_id = mine["roster_id"]
    # Free-agent upgrades to make now (`add_now`): the waiver read runs
    # alongside the rest of the briefing and is collected last, with a short
    # grace period past it (a fixed budget from here timed out under load).
    add_now_task = add_now.start(league_id, roster_id, season, week)

    matchups = (matchups_resp or {}).get("matchups") or []
    my_matchup = next((m for m in matchups if m.get("roster_id") == roster_id), None)
    opponent_matchup = None
    # A null matchup_id (bye / not scheduled) has no opponent; `None == None`
    # paired it with any other unscheduled roster.
    if my_matchup and my_matchup.get("matchup_id") is not None:
        opponent_matchup = next(
            (m for m in matchups
             if m.get("matchup_id") == my_matchup.get("matchup_id")
             and m.get("roster_id") != roster_id),
            None,
        )

    # The set lineups, read so they agree with the rosters: a matchup copy from
    # before a trade still starts the players who left (see `set_starters`).
    my_set_starters, _ = sleeper_tools.set_starters(mine, my_matchup)
    opp_roster = next((r for r in rosters
                       if opponent_matchup and r.get("roster_id") == opponent_matchup.get("roster_id")),
                      None)
    # Raw, "0" for an empty slot: zipped against the slot list, so an empty
    # seat keeps its place (and is reported as a lineup issue).
    opp_starters_raw = ([str(p) for p in sleeper_tools.set_starters(opp_roster, opponent_matchup)[0]]
                        if opp_roster
                        else [str(p) for p in (opponent_matchup or {}).get("starters") or []])
    opp_set_starters = [p for p in opp_starters_raw if p and p != "0"]
    # Everyone else he could start (his best-lineup risk figure): reserve and
    # taxi players cannot be started. Unknown roster: the matchup's players.
    opp_unavailable = {str(p) for p in ((opp_roster or {}).get("reserve") or [])} \
        | {str(p) for p in ((opp_roster or {}).get("taxi") or [])}
    opp_pool_ids = [str(p) for p in ((opp_roster or {}).get("players")
                                     or (opponent_matchup or {}).get("players") or [])
                    if p and str(p) not in opp_unavailable]
    opp_bench_ids = ([p for p in opp_pool_ids if p not in set(opp_set_starters)]
                     if opponent_matchup else None)

    # 4) Context shared by every player: opponent, weather, trailing usage.
    #    Opponents come from the cached schedule rather than the odds feed,
    #    which publishes several weeks at once.
    opponents = week_opponents(db, season, week)
    # Complete enough to call a missing team a bye (None: cache cold/partial).
    schedule = week_schedule(db, season, week)
    weather = await weather_task

    # Kickoffs plus ESPN's game state where cached: a final is final even
    # before the nominal game length has run out.
    games = week_games(db, season, week)
    usage = {
        row["player_id"]: row
        for row in db.get_usage_for_week(season, max(1, week - 1))
    }
    opp_matchup_starters = [str(p) for p in (opponent_matchup or {}).get("starters") or []]
    athletes = db.get_athletes_by_ids(list(dict.fromkeys(
        list(mine.get("players") or []) + list(opp_set_starters) + list(opp_bench_ids or [])
        + opp_matchup_starters)))
    # A starter whose game has kicked off stays in the matchup (and scores)
    # even once dropped or traded; the roster copy no longer shows him.
    opp_starters_raw, _ = merge_locked_starters(
        opp_starters_raw, opp_matchup_starters,
        lambda pid: (athletes.get(pid) or {}).get("team_id"), games)
    opp_set_starters = [p for p in opp_starters_raw if p and p != "0"]
    if opp_bench_ids is not None:
        opp_bench_ids = [p for p in opp_pool_ids if p not in set(opp_set_starters)]
    # Nothing left to decide this week (every player of mine with a game has
    # kicked off): the week the question is about is the next one. Sleeper's
    # state stays on the old week until its Tuesday/Wednesday rollover, and
    # this used to answer Monday night with an empty lineup and every starter
    # under move_to_bench.
    decided = week_decided(mine, athletes, games, my_matchup, opponent_matchup)
    if decided and week_defaulted and roll_over and week < LAST_REGULAR_WEEK:
        for task in (odds_task, add_now_task):
            if task is not None and not task.done():
                task.cancel()
        nxt = await get_weekly_briefing(league_id, roster_id=roster_id, week=week + 1,
                                        season=season, risk_mode=risk_mode, roll_over=False)
        if isinstance(nxt, dict) and nxt.get("success"):
            nxt["week_source"] = "rolled_over"
            nxt["previous_week"] = {
                **decided,
                "note": (f"Week {week} has no lineup decision left for you ({decided['summary']}); "
                         f"this is the week {week + 1} briefing. Pass week={week} for that week's view."),
            }
            return nxt
        # The next week could not be built: fall through to this week's view.
        odds_task = (asyncio.create_task(rm.season_odds(league_id, db=db))
                     if risk_mode == "auto" else None)
        add_now_task = add_now.start(league_id, roster_id, season, week)
    # Sleeper's player list is not the only injury source, and around kickoff it
    # is routinely the slower one. `player_injuries` holds the ESPN reports.
    injury_index = status_carryover.injury_index(db, season=season, week=week)
    freshness = db.get_data_freshness()

    # 5) Project mine and the opponent's projected starters.
    #    Reserve (IR) and taxi players cannot legally be started, so they must
    #    not compete for a slot — recommending one produces a lineup the league
    #    will reject.
    unavailable = set(mine.get("reserve") or []) | set(mine.get("taxi") or [])
    my_inputs = [
        p for p in (
            _build_player(pid, athletes, opponents, weather, usage, injury_index,
                          db=db, season=season, week=week)
            for pid in (mine.get("players") or [])
            if pid not in unavailable
        ) if p
    ]
    # His set starters first, then his bench: the set lineup is what the win
    # probability is computed against, the bench only feeds his best lineup.
    opp_ids = list(opp_set_starters) + list(opp_bench_ids or [])
    opp_inputs = [
        p for p in (
            _build_player(pid, athletes, opponents, weather, usage, injury_index,
                          db=db, season=season, week=week)
            for pid in opp_ids
        ) if p
    ]

    my_proj = await project_players(
        my_inputs, scoring=scoring_exact, num_teams=num_teams, season=season, week=week
    )
    opp_proj = await project_players(
        opp_inputs, scoring=scoring_exact, num_teams=num_teams, season=season, week=week
    )

    def _as_candidates(result):
        return [
            {
                "name": p["player"], "position": p["position"], "team": p["team"],
                "projected_points": p["projected_points"],
                "floor": p["floor"], "ceiling": p["ceiling"],
                # Read by the opponent's lineup issues (`opponent_lineup`).
                **({"injury_status": p["injury_status"]} if p.get("injury_status") else {}),
                **({"gameday_status": p["gameday_status"]} if p.get("gameday_status") else {}),
            }
            for p in (result or {}).get("projections") or []
        ]

    lineup_slots = {k: v for k, v in slots.items() if k in _PROJECTABLE}

    # Split what is already decided from what can still be changed. A player
    # whose game has kicked off carries his real score and no remaining
    # uncertainty; his slot leaves the optimization because it cannot be
    # refilled.
    my_points = (my_matchup or {}).get("players_points") or {}
    opp_points = (opponent_matchup or {}).get("players_points") or {}
    current_starters = list(my_set_starters)
    # Sleeper's `starters` follows `roster_positions` one to one, so the slot
    # a starter occupies is read off the league's own order — every starting
    # slot, projectable or not, or the two lists drift apart.
    slot_names = starting_slot_list(league.get("roster_positions"))
    # Deliberately not strict: an empty slot (Sleeper sends "0") or a roster
    # mid-edit makes the two lists disagree, and a missing slot label is
    # handled downstream.
    slot_of = dict(zip(current_starters, slot_names, strict=False))

    def _settled(candidates, points, slot_by_id=None):
        """Split into (locked, still open), folding in actual scores."""
        locked, open_ = [], []
        for cand in candidates:
            pid = cand.get("player_id")
            progress = progress_of(games.get(normalize_team(cand.get("team")) or ""))
            if progress <= 0.0:
                open_.append(cand)
                continue
            mean, share = settle(
                cand.get("projected_points") or 0.0, points.get(pid), progress
            )
            sd = (cand.get("ceiling", 0) - cand.get("floor", 0)) / 2.0 * share
            entry = {**cand, "projected_points": round(mean, 2), "sd": round(sd, 2)}
            if slot_by_id is not None:
                entry["slot"] = slot_by_id.get(pid)
            locked.append(entry)
        return locked, open_

    my_all = _with_ids(_as_candidates(my_proj), my_inputs)
    opp_all = _with_ids(_as_candidates(opp_proj), opp_inputs)
    # Kept so the week can be graded afterwards (get_weekly_retro) and so a
    # later check can say what moved. Only pre-kickoff numbers are written.
    # The signals behind each number go with it, for the accuracy loop.
    signals = {(p.get("player"), p.get("team")): signals_of(p)
               for res in (my_proj, opp_proj) for p in (res or {}).get("projections") or []}
    log_projections(db, season, week, scoring_exact,
                    [{**c, "signals": signals.get((c.get("name"), c.get("team")))}
                     for c in my_all + opp_all],
                    league_id=league_id, source="briefing", games=games)
    # Only players actually in the lineup are locked; a bench player whose game
    # has started is simply no longer available.
    started_ids = set(current_starters)
    my_locked, my_open = _settled(
        [c for c in my_all if c.get("player_id") in started_ids], my_points, slot_of
    )
    my_open += [
        c for c in my_all
        if c.get("player_id") not in started_ids
        and progress_of(games.get(normalize_team(c.get("team")) or "")) <= 0.0
    ]
    # The opponent: his set lineup (what P(win) is computed against, locked
    # starters at their actual points) and his best available lineup (the
    # "if he fixes it" risk figure), with what his set lineup costs him.
    opp_by_id = {c["player_id"]: c for c in opp_all if c.get("player_id")}
    opp_labels = {}
    for pid in opp_ids:
        if pid in opp_by_id:
            continue
        row = athletes.get(pid) or {}
        is_bye = bool(row) and bye_check(row.get("team_id"), None, schedule, week)["status"] == BYE
        opp_labels[pid] = {"name": row.get("full_name") or normalize_team(row.get("team_id")) or pid,
                           "position": row.get("position"), "team": row.get("team_id"),
                           "reason": "bye" if is_bye else "unprojectable"}
    opp_view = assess_opponent_lineup(
        slot_names, opp_starters_raw, opp_by_id, opp_bench_ids, opp_labels, games, opp_points,
    ) if opponent_matchup else None

    playoff_pct = None
    if odds_task is not None:
        try:
            odds = await odds_task
            playoff_pct = rm.roster_playoff_pct(odds, roster_id)
        except Exception as e:  # the season view is additive
            logger.debug(f"playoff odds unavailable for the briefing: {e}")
    # No opponent this week (bye / unscheduled): nothing to beat, so the
    # lineup is chosen without one rather than against an empty roster.
    lineup = await get_win_probability_lineup(
        your_players=my_open,
        opponent_players=opp_view["set_players"] if opp_view else None,
        slots=lineup_slots or None,
        locked_players=my_locked,
        risk_mode=risk_mode,
        playoff_pct=playoff_pct,
        opponent_best_players=opp_view["best_players"] if opp_view else None,
        opponent_basis="set_lineup",
    )

    # 6) What to actually change, named rather than left as a diff to eyeball
    # Resolve current starters the same way `_build_player` names them, or a
    # defense — which has no `full_name` — is never recognised as already
    # starting and shows up as a change every single week.
    current_names = set()
    for pid in my_set_starters:
        starter_row = athletes.get(pid)
        if not starter_row:
            continue
        name = starter_row.get("full_name") or normalize_team(starter_row.get("team_id")) or pid
        current_names.add(name)
    recommended = (lineup or {}).get("recommended_lineup") or []
    recommended_names = {s["player"] for s in recommended}
    changes = [
        {"slot": s["slot"], "start": s["player"], "projected_points": s["mean"]}
        for s in recommended if s["player"] not in current_names
    ]
    # Starters the recommended lineup sits.
    move_to_bench = sorted(current_names - recommended_names)
    # The whole bench of the recommended lineup: every rostered player outside
    # it (IR and taxi apart), projected or not -- not only the starters it
    # sits, which is all this list used to hold (VLBG showed ["Jordan Love"]
    # with Mahomes and Andrews also on the bench).
    projected_of = {c.get("player_id"): c.get("projected_points") for c in my_all}
    bench_rows = []
    for pid in mine.get("players") or []:
        if pid in unavailable:
            continue
        row = athletes.get(pid) or {}
        name = row.get("full_name") or normalize_team(row.get("team_id")) or pid
        if name in recommended_names:
            continue
        bench_rows.append((-(projected_of.get(pid) or 0.0), name))
    bench = [name for _, name in sorted(set(bench_rows))]

    # 6b) Questionable starters whose inactives come after the replacements
    #     lock (a Monday-night starter, Sunday alternatives): when the call
    #     has to be made, and which one (see `late_risk`).
    late_game_risk = await _late_game_risk(
        recommended, my_all, my_proj, my_inputs, games,
        league=league, rosters=rosters, mine=mine, db=db, season=season, week=week)

    _mark_late_decisions(recommended, changes, late_game_risk)

    # 7) Injury moves on my roster since a week ago
    from datetime import UTC, datetime, timedelta
    since = (datetime.now(UTC) - timedelta(days=7)).isoformat()
    # The timeline is keyed by ESPN report ids, the roster by Sleeper ids, so
    # the roster is translated through the name/team index first. Passing the
    # Sleeper ids straight through matched nothing — the briefing reported no
    # moves on a roster where two players had just been downgraded.
    my_report_ids = report_ids_for(
        [athletes[pid] for pid in (mine.get("players") or []) if pid in athletes],
        injury_index,
    )
    # Filtered in SQL, not afterwards: a league-wide page of 500 can be filled
    # entirely by other teams' players (or by a feed backfill) and leave the
    # briefing claiming nothing moved on a roster where something did.
    injury_changes = _status_moves(
        db.get_injury_status_changes(since=since, limit=100, player_ids=my_report_ids)
        if my_report_ids else []
    )

    projected_ids = {p["player_id"] for p in my_inputs}
    unprojectable, on_bye = [], []
    for pid in (mine.get("players") or []):
        if pid in projected_ids or pid in unavailable:
            continue
        row = athletes.get(pid) or {}
        # Team defenses have no name in the athlete rows, so fall back to the
        # id, which for a DEF *is* the team code.
        label = row.get("full_name") or pid
        # Named as a bye only when the week's schedule is complete enough to
        # prove it; otherwise it stays "could not price".
        if row and bye_check(row.get("team_id"), None, schedule, week)["status"] == BYE:
            on_bye.append(label)
        else:
            unprojectable.append(label)
    # Players the projection zeroed or nearly zeroed for injury. Before this
    # they vanished: priced (so not `not_projected`), both sources agreeing (so
    # no `injury_source_conflicts`), not starting (so not in `bench`) — Brock
    # Bowers, Out with news saying he would play, was simply absent.
    lineup_ids = {s.get("player_id") for s in recommended if s.get("player_id")}
    lineup_names = {s["player"] for s in recommended}
    unavailable_now = [
        {
            "player": p["name"], "position": p["position"],
            "status": p["injury_detail"]["status"],
            "source": p["injury_detail"]["source"],
            "sleeper_status": p["injury_detail"]["sleeper_status"],
            "report_status": p["injury_detail"]["report_status"],
            "injury_type": p["injury_detail"].get("injury_type"),
            "in_recommended_lineup": p["player_id"] in lineup_ids or p["name"] in lineup_names,
            **practice_fields(p.get("practice")),
        }
        for p in my_inputs
        if p.get("injury_detail") and misses_this_week(p["injury_detail"]["status"])
    ]
    # The week's real practice line for every designated player of mine, so a
    # questionable starter's DNP-DNP reads differently from his LP-FP.
    practice_watch = [
        {
            "player": p["name"], "position": p["position"],
            "status": (p.get("injury_detail") or {}).get("status"),
            "in_recommended_lineup": p["player_id"] in lineup_ids or p["name"] in lineup_names,
            **practice_fields(p.get("practice")),
            "practice_days": (p.get("practice") or {}).get("days") or [],
        }
        for p in my_inputs
        if p.get("injury_detail") or p.get("practice")
    ]
    ir = audit_roster(mine, league.get("settings") or {}, athletes, injury_index, db)

    # Stashed players are listed separately: they are on the roster on purpose,
    # not a gap to fill.
    reserved = [
        (athletes.get(pid) or {}).get("full_name") or pid
        for pid in sorted(unavailable)
    ]

    # Whether live Vegas lines reached the projections. Without them defenses
    # and kickers fall back to a constant and every game-script signal is
    # neutral, which is worth stating rather than leaving to be inferred.
    vegas_active = bool((my_proj or {}).get("vegas_active"))

    # Points already on the board, reported alongside the probability that now
    # accounts for them.
    points_so_far = (my_matchup or {}).get("points")
    add_now_block = await add_now.collect(add_now_task)
    opponent_points_so_far = (opponent_matchup or {}).get("points")

    return create_success_response({
        "vegas_active": vegas_active,
        # How old the feeds behind this advice are. A lineup call made against a
        # day-old injury report looks identical to one made against a fresh one
        # unless the age is stated.
        "data_freshness": freshness,
        "stale_data_warnings": _staleness_warnings(freshness)
        + ([roster_state["warning"]] if roster_state["warning"] else []),
        "rosters_stale": roster_state["stale"],
        "rosters_snapshot_age_seconds": roster_state["snapshot_age_seconds"],
        "points_so_far": points_so_far,
        "opponent_points_so_far": opponent_points_so_far,
        # Set once no player of yours with a game is still to kick off:
        # {decided, final, points, opponent_points, outcome, summary}. The
        # lineup below is then the one that played; nothing can be changed.
        "week_status": decided,
        "win_probability_basis": (
            "live: actual points for players whose game has kicked off "
            "(no remaining variance), projections for the rest"
        ),
        "locked_players": (lineup or {}).get("locked_players") or [],
        "league": {
            "league_id": league_id, "name": league.get("name"),
            "scoring": scoring, "ppr": _scoring_ppr(league),
            "scoring_used": scoring_exact.model.summary(),
            "slots": slots, "num_teams": num_teams,
        },
        "week": week,
        "season": season,
        # Where season/week came from when not passed: nfl_state, or a
        # fallback (cached_state / schedule / calendar) during an outage.
        "week_source": week_source,
        "roster_id": roster_id,
        "record": {
            "wins": (mine.get("settings") or {}).get("wins"),
            "losses": (mine.get("settings") or {}).get("losses"),
        },
        "opponent_roster_id": (opponent_matchup or {}).get("roster_id"),
        "win_probability": (lineup or {}).get("win_probability"),
        # What the lineup optimises and why (auto: this week's P(win) and the
        # season's playoff odds), and — when it differs from the
        # points-optimal lineup — the trade-off in P(win) and mean.
        "risk_mode": (lineup or {}).get("risk_mode"),
        "risk_mode_requested": risk_mode,
        "risk_reason": (lineup or {}).get("risk_reason"),
        "risk_adjustment": (lineup or {}).get("risk_adjustment"),
        "playoff_pct": playoff_pct,
        "points_optimal_win_probability": (lineup or {}).get("points_optimal_win_probability"),
        "points_optimal_projected": (lineup or {}).get("points_optimal_projected"),
        "projected_points": (lineup or {}).get("projected_points"),
        "projected_sd": (lineup or {}).get("projected_sd"),
        # The opponent on the lineup he has SET (what win_probability and
        # risk_mode use); his best available lineup is the risk figure. A jump
        # in opponent_projected_points between two days is usually him fixing
        # an empty / bye / Out slot listed in opponent_lineup_issues.
        "opponent_projected_points": (lineup or {}).get("opponent_projected_points"),
        "opponent_projected_sd": (lineup or {}).get("opponent_projected_sd"),
        "opponent_projection_basis": "set_lineup" if opp_view else None,
        "opponent_set_lineup_points": (opp_view or {}).get("set_lineup_points"),
        "opponent_best_lineup_points": (opp_view or {}).get("best_lineup_points"),
        "opponent_points_at_risk": (opp_view or {}).get("points_at_risk"),
        "win_probability_if_opponent_fixes_lineup":
            (lineup or {}).get("win_probability_if_opponent_fixes_lineup"),
        "opponent_lineup_issues": (opp_view or {}).get("lineup_issues") or [],
        "opponent_best_lineup_changes": (opp_view or {}).get("best_lineup_changes"),
        "opponent_set_lineup": (opp_view or {}).get("set_lineup"),
        "opponent_locked_players": (opp_view or {}).get("locked") or [],
        "opponent_projection_note": explain(opp_view) if opp_view else None,
        "recommended_lineup": recommended,
        "changes": changes,
        # Per at-risk starter of the recommended lineup: kickoff, expected
        # inactives, keep / swap / wait and the decision deadline (Vienna time).
        "late_game_risk": late_game_risk,
        # Free agents to add right now: real upgrades, instant adds (no
        # waiver period), each with the drop and the deadline -- the earliest
        # kickoff of the add, the starter he replaces and the drop (a locked
        # player can be neither benched nor dropped). Empty when none.
        "add_now": add_now_block,
        # Every active-roster player outside recommended_lineup, highest
        # projection first; move_to_bench = the set starters among them.
        "bench": bench,
        "move_to_bench": move_to_bench,
        "injury_changes": injury_changes,
        # Where the two injury feeds disagreed on one of your players. The more
        # severe reading was used; this says which and from where, because a
        # lineup call made on the milder one is the error worth seeing.
        "injury_source_conflicts": [
            {"player": p["name"], "used": p["injury_detail"]["status"],
             "sleeper": p["injury_detail"]["sleeper_status"],
             "report": p["injury_detail"]["report_status"]}
            for p in my_inputs
            if p.get("injury_detail")
            and p["injury_detail"]["sleeper_status"] != p["injury_detail"]["report_status"]
            and not p["injury_detail"].get("carried_over")
        ],
        # Statuses the feeds still carry from a game already played, read for
        # the next one instead (`status_carryover`): an Out / Doubtful from
        # last game is an open question until the next practice report, not
        # a zero. `from` is what the feeds say, `status` what was priced.
        "statuses_carried_over": [
            {"player": p["name"], "status": p["injury_detail"]["status"],
             "from": p["injury_detail"]["carried_over"].get("from"),
             "injury_type": p["injury_detail"].get("injury_type"),
             "note": p["injury_detail"]["carried_over"].get("note")}
            for p in my_inputs
            if (p.get("injury_detail") or {}).get("carried_over")
        ],
        # Sleeper designations that no longer hold: priced as healthy. `basis`
        # says why -- final_report (off the team's final practice report),
        # news (a report saying so), returned_in_game (set while he was
        # questionable to return in the team's last game, and he came back).
        "designations_cleared": [
            {"player": p["name"], **p["designation_cleared"]}
            for p in my_inputs if p.get("designation_cleared")
        ],
        # Teams with no game this week, per the cached schedule.
        "on_bye": on_bye,
        # Anything else the projection layer could not price (no team, no
        # position, or a schedule too incomplete to tell a bye from a gap).
        "not_projected": unprojectable,
        # Rostered players with no NFL team (released / unsigned): no game to
        # score in, never locked -- drop them now (`teamless`).
        "teamless_on_roster": teamless_rostered(mine.get("players") or [], athletes,
                                                mine.get("reserve")),
        "unavailable": unavailable_now,
        # practice_source None = no report published for him (never inferred).
        "practice_reports": practice_watch,
        "ir_moves": [m for m in ir["moves"] if m["action"] != "not_eligible"],
        "reserve": reserved,
    })
