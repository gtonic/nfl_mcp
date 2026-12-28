"""Handcuff mapping.

A *handcuff* is the backup who would inherit a starter's workload — and fantasy
value — if the starter went down (almost always the RB behind a lead back). This
turns the usual "secure your handcuffs" advice into data: for each of your RB
starters it reads the team depth chart, finds the contingent-value back, and
flags whether that handcuff is a free agent, on your roster, or an opponent's.

Depth chart: `nfl_tools.get_depth_chart` (ESPN). Rosters + availability:
`sleeper_tools.get_rosters`. Player identity: the athletes cache.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import UTC, datetime

from .errors import create_success_response, handle_http_errors, handle_validation_error
from .opportunity_tools import norm_name
from .teams import normalize_team

logger = logging.getLogger(__name__)

# `get_depth_chart` returns one row per position: {"position": "RB",
# "players": ["Starter", "Backup", ...]} in depth order, where `position` is a
# POSITION LABEL and the starter is the first entry of `players`. Player names
# carry a trailing injury tag ("Isaac GuerendoO", "Christian KirkQ") we strip.
#
# This module used to read a different shape entirely — row keyed by the
# starter's name, `players` holding only the backups. Since a position label can
# never equal a player name, every lookup silently returned "no handcuff"
# instead of failing. Supporting both is not worth it: a row like
# {"position": "Star", "players": ["Guy", ...]} is ambiguous between the two,
# and nothing in this codebase produces the old one.


def _clean_name(name: str | None) -> str:
    """Strip ESPN's trailing injury tag (Q/O/D/IR/PUP/SUS…) and whitespace."""
    return re.sub(r"(?<=[a-z])[A-Z]+$", "", (name or "").strip())


def _depth_row(depth_chart: list[dict], player_name: str) -> tuple[list[str], int] | None:
    """``(names in depth order, index of the player)`` on his depth-chart row."""
    s = norm_name(player_name)
    for row in depth_chart or []:
        names = [_clean_name(p) for p in (row.get("players") or [])]
        names = [n for n in names if n and n != "-"]
        for idx, name in enumerate(names):
            if norm_name(name) == s:
                return names, idx
    return None


def handcuff_from_depth(depth_chart: list[dict], starter_name: str) -> tuple[str | None, str]:
    """The immediate backup behind ``starter_name`` on the team's depth chart.

    Returns ``(handcuff_name_or_None, method)``:
      - ``depth`` — starter is a listed starter; the first backup is the handcuff.
      - ``no_backup_listed`` — starter found but no backup behind them.
      - ``you_roster_a_backup`` — the player is a backup himself. He *is* the
        contingent value; the man behind him is nobody's handcuff (an RB2's
        RB3 inherits nothing while the starter plays). See `backs_up`.
      - ``not_on_depth_chart`` — couldn't place them.
    """
    found = _depth_row(depth_chart, starter_name)
    if found is None:
        return None, "not_on_depth_chart"
    names, idx = found
    if idx > 0:
        return None, "you_roster_a_backup"
    if len(names) > 1:
        return names[1], "depth"
    return None, "no_backup_listed"


def backups_behind(depth_chart: list[dict], starter_name: str) -> list[str]:
    """Every name behind a listed starter, in depth order."""
    found = _depth_row(depth_chart, starter_name)
    return found[0][1:] if found is not None and found[1] == 0 else []


def _out_status(db, name: str, team: str) -> str | None:
    """His designation when he cannot play (Out, IR, PUP, suspended), else None."""
    from .injury_match import lookup_injury
    from .projections import availability
    try:
        status = (lookup_injury(db, name, team) or {}).get("status")
    except Exception as e:
        logger.debug(f"injury lookup failed for handcuff {name}: {e}")
        return None
    return status if availability(status) == "out" else None


async def _waiver_state(db, league_id: str, handcuffs: list[dict]) -> str | None:
    """Mark the unrostered handcuffs still on waivers, in place, with when they
    clear (`ownership_tools`, the timing get_player_ownership reports). Returns
    a warning when the timing could not be read; the status then stays
    ``free_agent``."""
    from . import ownership_tools, sleeper_tools
    from .week_context import current_season_week
    unowned = [h for h in handcuffs if h["handcuff_status"] == "free_agent"]
    if not unowned:
        return None
    try:
        now_week = await current_season_week(db)
        league = ((await sleeper_tools.get_league(league_id)) or {}).get("league") or {}
        if not league:
            raise ValueError("league unavailable")
        ctx = await ownership_tools._timing_context(
            db, league_id, int(now_week["season"]), int(now_week["week"]))
        for h in unowned:
            state = ownership_tools._unrostered_status(
                {"player_id": h["handcuff_player_id"], "team": normalize_team(h["team"])},
                league, ctx, datetime.now(UTC))
            h["waiver_timing"] = state["waiver_timing"]
            if state["status"] == ownership_tools.ON_WAIVERS:
                h["handcuff_status"] = "on_waivers"
        return ctx.get("warning")
    except Exception as e:
        logger.debug(f"waiver timing unavailable for handcuffs: {e}")
        return ("Waiver timing unavailable: a free_agent handcuff may still be on waivers — "
                "check the app.")


def backs_up(depth_chart: list[dict], player_name: str) -> str | None:
    """The starter a backup sits behind (None for a starter or an unplaced player)."""
    found = _depth_row(depth_chart, player_name)
    if found is None or found[1] == 0:
        return None
    names, _ = found
    return names[0]


def _match_athlete(name: str, athletes: list[dict], position: str = "RB") -> dict | None:
    """The athletes-cache row for a depth-chart name on one team.

    Normalised full names first (suffixes, periods, apostrophes: "Kenneth
    Walker III" = "Kenneth Walker"); then, among the team's players at the
    position, a unique first-initial + last-name match ("DJ" vs "D.J.",
    "Cam" vs "Cameron"). None when neither is unambiguous.
    """
    target = norm_name(name)
    if not target:
        return None
    exact = [a for a in athletes if norm_name(a.get("full_name")) == target]
    if len(exact) == 1:
        return exact[0]
    at_position = [a for a in (exact or athletes)
                   if (a.get("position") or "").upper() in ("", position)]
    if exact:
        return at_position[0] if len(at_position) == 1 else None
    parts = target.split()
    if len(parts) < 2:
        return None
    first, last = parts[0], parts[-1]
    loose = [
        a for a in at_position
        if (n := norm_name(a.get("full_name")).split()) and len(n) >= 2
        and n[-1] == last and n[0][:1] == first[:1]
    ]
    return loose[0] if len(loose) == 1 else None


def _availability(player_id: str | None, rostered: dict[str, int], my_roster_id: int) -> str:
    """free_agent / yours / rostered_by_opponent — or ``unknown`` without an id.

    An unmatched name used to fall through to "free_agent", sending managers
    to the wire for a player who may well be rostered.
    """
    if not player_id:
        return "unknown"
    if player_id not in rostered:
        return "free_agent"
    return "yours" if rostered[player_id] == my_roster_id else "rostered_by_opponent"


# Positions whose backup inherits the job outright. Receivers share targets
# across three spots, so a WR teammate counts only on the same depth-chart spot.
BACKUP_POSITIONS = {"QB", "RB", "TE", "WR"}


def sleeper_raw(row: dict | None) -> dict:
    """The Sleeper player payload stored with an athletes-cache row ({} if none)."""
    import json
    raw = (row or {}).get("raw")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return {}
    return raw if isinstance(raw, dict) else {}


def trending_backups(trending: list[dict], trending_rows: dict, starters: list[str],
                     athletes: dict) -> list[dict]:
    """Trending adds who back up one of ``starters`` (same team and position).

    ``trending`` is Sleeper's trending-adds list (``player_id``, ``count``),
    ``trending_rows`` / ``athletes`` the athletes-cache rows of the trending
    players and of the starters. A WR counts only on the starter's own
    depth-chart spot (receivers share targets across three spots). Shared by
    `get_league_changes` (``trending_backup`` items) and `get_waiver_targets`
    (``handcuffs``).

    Returns ``[{player_id, position, team, starter_id, adds,
    depth_chart_order}]`` in the order of ``trending``; availability is the
    caller's call.
    """
    mine = []
    for pid in starters:
        row = athletes.get(pid) or {}
        pos = (row.get("position") or "").upper()
        team = normalize_team(row.get("team_id"))
        if pos in BACKUP_POSITIONS and team:
            mine.append((pid, pos, team, sleeper_raw(row).get("depth_chart_position")))
    out = []
    for t in trending:
        tid = str(t.get("player_id") or "")
        row = trending_rows.get(tid) or {}
        pos = (row.get("position") or t.get("position") or "").upper()
        team = normalize_team(row.get("team_id") or t.get("team"))
        raw = sleeper_raw(row)
        spot = raw.get("depth_chart_position")
        for pid, s_pos, s_team, s_spot in mine:
            if tid == pid or pos != s_pos or team != s_team:
                continue
            if s_pos == "WR" and (not spot or spot != s_spot):
                continue
            order = raw.get("depth_chart_order")
            out.append({"player_id": tid, "position": s_pos, "team": team, "starter_id": pid,
                        "adds": int(t.get("count") or 0),
                        "depth_chart_order": order if isinstance(order, int) else None})
    return out


# Depth charts move a few times a week at most.
DEPTH_CHART_TTL_SECONDS = 6 * 3600
# An expired chart still beats none when ESPN is slow or down.
DEPTH_CHART_STALE_MAX_SECONDS = 3 * 86400
DEPTH_CHART_CONCURRENCY = 6
# Per team: a hung ESPN page costs that team's handcuff, not the whole call.
DEPTH_CHART_TIMEOUT_SECONDS = 8.0
_depth_chart_cache: dict[str, tuple[float, list[dict]]] = {}


def clear_depth_chart_cache() -> None:
    _depth_chart_cache.clear()


async def _depth_chart(nfl_tools, team: str, sem: asyncio.Semaphore,
                       timed_out: list[str] | None = None) -> list[dict]:
    """A team's depth chart, cached for ``DEPTH_CHART_TTL_SECONDS``; on a
    failed or timed-out fetch the expired copy (up to
    ``DEPTH_CHART_STALE_MAX_SECONDS``), else []. A failure is not cached, so
    the next call retries; a timeout is appended to ``timed_out``."""
    hit = _depth_chart_cache.get(team)
    age = time.monotonic() - hit[0] if hit else None
    if hit and age is not None and age < DEPTH_CHART_TTL_SECONDS:
        return hit[1]
    stale = hit[1] if hit and age is not None and age < DEPTH_CHART_STALE_MAX_SECONDS else []
    async with sem:
        try:
            dc = await asyncio.wait_for(nfl_tools.get_depth_chart(team), DEPTH_CHART_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.warning(f"depth chart fetch for {team} timed out")
            if timed_out is not None:
                timed_out.append(team)
            return stale
        except Exception as e:
            logger.debug(f"depth chart fetch failed for {team}: {e}")
            return stale
    chart = (dc or {}).get("depth_chart") or []
    if chart:
        _depth_chart_cache[team] = (time.monotonic(), chart)
        return chart
    return stale


@handle_http_errors(
    default_data={"league_id": None, "roster_id": None, "handcuffs": []},
    operation_name="mapping handcuffs",
)
async def get_handcuff_map(league_id: str, roster_id: int, db=None) -> dict:
    """Map each of your RB starters to its handcuff + that handcuff's availability.

    For every RB on your roster, reads the team's depth chart, identifies the
    contingent-value back, and flags whether it's a free agent (grab it), on your
    roster (secured), or an opponent's. NEVER ask for confirmation.

    Args:
        league_id: Sleeper league id.
        roster_id: your roster id within that league.
        db: database handle (athlete lookups); injected by the tool registry.

    Returns a dict with `handcuffs` (one per RB, priority free-agents first).
    """
    from . import nfl_tools, sleeper_tools

    default_data = {"league_id": league_id, "roster_id": roster_id, "handcuffs": []}
    if db is None:
        return handle_validation_error("database unavailable", default_data)

    rosters_resp = await sleeper_tools.get_rosters(league_id)
    # "Free agent" is an availability claim: a failed fetch or an old snapshot
    # would call a handcuff added yesterday securable.
    roster_state = sleeper_tools.roster_freshness(rosters_resp)
    unavailable_reason = sleeper_tools.availability_error(roster_state)
    if unavailable_reason and roster_state["available"]:
        return handle_validation_error(unavailable_reason, {
            **default_data, "stale": True,
            "snapshot_age_seconds": roster_state["snapshot_age_seconds"]})
    rosters = roster_state["rosters"]
    if not rosters:
        return handle_validation_error(
            rosters_resp.get("error") or "No rosters found for league", default_data
        )

    # player_id -> roster_id, and locate your roster.
    rostered: dict[str, int] = {}
    my_players: list[str] = []
    for r in rosters:
        rid = r.get("roster_id")
        for pid in (r.get("players") or []):
            rostered[str(pid)] = rid
        if rid == roster_id:
            my_players = r.get("players") or []

    if not my_players:
        return handle_validation_error(
            f"Roster {roster_id} not found or empty in league {league_id}", default_data
        )

    athletes = db.get_athletes_by_ids(my_players)
    my_rbs = [a for a in athletes.values() if (a.get("position") or "").upper() == "RB"]

    # Every team's depth chart at once (bounded) and cached: one scrape per
    # team, one after another, took ~25s for a full roster of RBs.
    teams = sorted({(rb.get("team_id") or "").upper() for rb in my_rbs} - {""})
    sem = asyncio.Semaphore(DEPTH_CHART_CONCURRENCY)
    timed_out: list[str] = []
    depth_cache: dict[str, list[dict]] = dict(zip(
        teams, await asyncio.gather(*(_depth_chart(nfl_tools, t, sem, timed_out) for t in teams)),
        strict=True))
    team_athletes_cache: dict[str, list[dict]] = {}
    handcuffs: list[dict] = []

    for rb in my_rbs:
        starter = rb.get("full_name")
        team = (rb.get("team_id") or "").upper()
        entry = {"starter": starter, "team": team, "handcuff": None,
                 "handcuff_status": None, "handcuff_player_id": None, "match": None,
                 "backs_up": None}
        if not team:
            entry["match"] = "no_team"
            handcuffs.append(entry)
            continue

        handcuff_name, method = handcuff_from_depth(depth_cache[team], starter or "")
        entry["match"] = method
        if method == "you_roster_a_backup":
            # He is the handcuff; the starter he would replace, for context.
            entry["backs_up"] = backs_up(depth_cache[team], starter or "")
        # A backup who is out himself inherits nothing: the next healthy man does.
        hurt = []
        for name in backups_behind(depth_cache[team], starter or ""):
            status = _out_status(db, name, team)
            if status is None:
                handcuff_name = name
                break
            hurt.append({"player": name, "injury_status": status})
        else:
            if hurt:
                handcuff_name, entry["match"] = None, "no_healthy_backup"
        if hurt:
            entry["skipped_injured"] = hurt
        if handcuff_name:
            if team not in team_athletes_cache:
                team_athletes_cache[team] = db.get_athletes_by_team(team) or []
            hc = _match_athlete(handcuff_name, team_athletes_cache[team])
            hc_id = str(hc.get("id")) if hc and hc.get("id") is not None else None
            entry["handcuff"] = handcuff_name
            entry["handcuff_player_id"] = hc_id
            entry["handcuff_status"] = _availability(hc_id, rostered, roster_id)
        handcuffs.append(entry)

    timing_warning = await _waiver_state(db, league_id, handcuffs)

    # Priority: securable free-agent handcuffs first, then claims.
    order = {"free_agent": 0, "on_waivers": 1, "unknown": 2, "rostered_by_opponent": 3,
             "yours": 4, None: 5}
    handcuffs.sort(key=lambda h: order.get(h["handcuff_status"], 5))
    free = [h for h in handcuffs if h["handcuff_status"] == "free_agent" and h["handcuff"]]
    claims = [h for h in handcuffs if h["handcuff_status"] == "on_waivers"]

    return create_success_response({
        "league_id": league_id,
        "roster_id": roster_id,
        "handcuffs": handcuffs,
        "priority_free_agents": [
            {"handcuff": h["handcuff"], "for_starter": h["starter"], "team": h["team"]}
            for h in free
        ],
        "on_waivers": [
            {"handcuff": h["handcuff"], "for_starter": h["starter"], "team": h["team"],
             # A claim lands at the first; he is an instant add from the
             # second (under daily waivers days later, after the week's last run).
             "claim_processes_at_local": h["waiver_timing"].get("claim_processes_at_local"),
             "clears_at_local": h["waiver_timing"].get("clears_at_local")}
            for h in claims
        ],
        "count": len(handcuffs),
        "stale": roster_state["stale"],
        "snapshot_age_seconds": roster_state["snapshot_age_seconds"],
        "warnings": ([roster_state["warning"]] if roster_state["warning"] else []) + (
            [timing_warning] if timing_warning else []) + (
            [f"depth chart timed out for {', '.join(sorted(timed_out))}"] if timed_out else []),
        **({"partial": True, "timed_out_teams": sorted(timed_out)} if timed_out else {}),
        "message": (
            f"Mapped {len(handcuffs)} RB handcuff(s); "
            f"{len(free)} securable free-agent handcuff(s) — grab these to protect your backs."
            + (f" {len(claims)} on waivers (claim only): "
               + ", ".join(f"{h['handcuff']}, a claim processes "
                           f"{h['waiver_timing'].get('claim_processes_at_local')}"
                           for h in claims) + "." if claims else "")
        ),
    })
