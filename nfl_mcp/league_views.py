"""Readable views of a league's rosters and matchups for the MCP tools.

`sleeper_tools.get_rosters` and `get_matchups` attach an enrichment object to
every player (practice week, usage, matchup): about 900 characters each, and
twice for a starter. For a whole league that is 200,000 to 340,000 characters,
more than an MCP client takes in one result -- the roster check of week 16
2026 got both answers back as files and read them with jq. The enriched
objects also carry no team, and no name for a defense.

The other tools read the full shape in-process and keep doing so. What a
client asking for the league wants is who is on which roster and what he
scored: `shape_rosters` / `shape_matchups` return that by default (``detail``
"compact"), narrow the answer to one roster or one matchup (``roster_id``),
and leave the full shape to ``detail`` "full".
"""
from __future__ import annotations

import logging

from .teams import normalize_team

logger = logging.getLogger(__name__)

COMPACT = "compact"
FULL = "full"
DETAILS = (COMPACT, FULL)
EMPTY_SLOT = "0"

_FULL_HINT = ("detail='full' adds Sleeper's raw lists and the per-player enrichment "
              "(practice week, usage, matchup): about 25,000 characters a roster, so pass "
              "roster_id with it")


def normalize_detail(detail: str | None) -> str:
    """``detail`` as one of `DETAILS` (None: compact); ValueError otherwise."""
    value = (detail or COMPACT).strip().lower()
    if value not in DETAILS:
        raise ValueError(f"detail must be one of {', '.join(DETAILS)}")
    return value


def _ids(*lists) -> list[str]:
    seen: dict[str, None] = {}
    for ids in lists:
        for pid in ids or []:
            if pid is not None and str(pid) != EMPTY_SLOT:
                seen.setdefault(str(pid))
    return list(seen)


def player_lookup(db, ids: list[str]) -> dict[str, dict]:
    """``{player_id: athlete row}`` for the ids, {} without a database."""
    if db is None or not ids or not hasattr(db, "get_athletes_by_ids"):
        return {}
    try:
        found = db.get_athletes_by_ids(ids)
        return found if isinstance(found, dict) else {}
    except Exception as e:
        logger.debug(f"league view: athletes unavailable: {e}")
        return {}


def player_row(pid, known: dict[str, dict]) -> dict:
    """``{player_id, name, position, team}``; a defense is named after its
    team, an unknown id keeps the id alone."""
    pid = str(pid)
    if pid == EMPTY_SLOT:
        return {"player_id": pid, "name": None, "empty_slot": True}
    row = known.get(pid) or {}
    name = (row.get("full_name") or "").strip() or " ".join(
        part for part in (row.get("first_name"), row.get("last_name")) if part).strip()
    team = normalize_team(row.get("team_id")) or (None if pid.isdigit() else normalize_team(pid))
    position = row.get("position") or (None if pid.isdigit() else "DEF")
    return {"player_id": pid, "name": name or (f"{team} D/ST" if position == "DEF" and team else None),
            "position": position, "team": team}


def compact_roster(roster: dict, known: dict[str, dict]) -> dict:
    """One roster as ``{roster_id, owner_id, settings, starters, bench,
    reserve, taxi}``: starters in slot order, the bench without reserve and
    taxi."""
    starters = [str(p) for p in roster.get("starters") or []]
    reserve = [str(p) for p in roster.get("reserve") or []]
    taxi = [str(p) for p in roster.get("taxi") or []]
    elsewhere = {*starters, *reserve, *taxi}
    bench = [str(p) for p in roster.get("players") or [] if str(p) not in elsewhere]
    out = {
        "roster_id": roster.get("roster_id"),
        "owner_id": roster.get("owner_id"),
        **({"co_owners": roster["co_owners"]} if roster.get("co_owners") else {}),
        "settings": roster.get("settings"),
        **({"metadata": roster["metadata"]} if roster.get("metadata") else {}),
        "starters": [player_row(p, known) for p in starters],
        "bench": [player_row(p, known) for p in bench],
        "reserve": [player_row(p, known) for p in reserve],
        "taxi": [player_row(p, known) for p in taxi],
    }
    return out


def compact_matchup(entry: dict, known: dict[str, dict]) -> dict:
    """One side of a matchup as ``{roster_id, matchup_id, points, starters,
    bench}``, each player with his points."""
    starters = [str(p) for p in entry.get("starters") or []]
    scored = entry.get("players_points") or {}
    lined = entry.get("starters_points") or []

    def points(pid: str, slot: int | None = None):
        if slot is not None and slot < len(lined) and lined[slot] is not None:
            return lined[slot]
        return scored.get(pid)

    bench = [str(p) for p in entry.get("players") or [] if str(p) not in set(starters)]
    return {
        "roster_id": entry.get("roster_id"),
        "matchup_id": entry.get("matchup_id"),
        "points": entry.get("points"),
        **({"custom_points": entry["custom_points"]} if entry.get("custom_points") is not None else {}),
        "starters": [{**player_row(p, known), "points": points(p, i)} for i, p in enumerate(starters)],
        "bench": [{**player_row(p, known), "points": points(p)} for p in bench],
    }


def _shape(result: dict, key: str, rows: list[dict], detail: str, roster_id: int | None) -> dict:
    out = {**result, key: rows, "count": len(rows), "detail": detail}
    if roster_id is not None:
        out["roster_id"] = roster_id
    if detail == COMPACT:
        out["detail_note"] = _FULL_HINT
    return out


def _unknown_roster(result: dict, key: str, rows: list[dict], roster_id: int) -> dict:
    known = sorted(r.get("roster_id") for r in rows if isinstance(r.get("roster_id"), int))
    return {**result, key: [], "count": 0, "success": False,
            "error": f"roster_id {roster_id} is not in this league (roster ids: {known})"}


def shape_rosters(result: dict, db, roster_id: int | None = None, detail: str = COMPACT) -> dict:
    """A `sleeper_tools.get_rosters` response narrowed to ``roster_id`` and,
    with ``detail`` "compact", reduced to names (`compact_roster`)."""
    rows = result.get("rosters") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not result.get("success", True):
        return result
    picked = rows if roster_id is None else [r for r in rows if r.get("roster_id") == roster_id]
    if roster_id is not None and not picked:
        return _unknown_roster(result, "rosters", rows, roster_id)
    if detail == COMPACT:
        known = player_lookup(db, _ids(*(r.get(k) for r in picked
                                         for k in ("players", "starters", "reserve", "taxi"))))
        picked = [compact_roster(r, known) for r in picked]
    return _shape(result, "rosters", picked, detail, roster_id)


def shape_matchups(result: dict, db, roster_id: int | None = None, detail: str = COMPACT) -> dict:
    """A `sleeper_tools.get_matchups` response narrowed to the matchup of
    ``roster_id`` (his side first, then his opponent's) and, with ``detail``
    "compact", reduced to names and points (`compact_matchup`)."""
    rows = result.get("matchups") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not result.get("success", True):
        return result
    picked = rows
    if roster_id is not None:
        mine = next((m for m in rows if m.get("roster_id") == roster_id), None)
        if mine is None:
            return _unknown_roster(result, "matchups", rows, roster_id)
        game = mine.get("matchup_id")
        picked = [mine, *(m for m in rows if m is not mine and game is not None
                          and m.get("matchup_id") == game)]
    if detail == COMPACT:
        known = player_lookup(db, _ids(*(m.get(k) for m in picked for k in ("players", "starters"))))
        picked = [compact_matchup(m, known) for m in picked]
    return _shape(result, "matchups", picked, detail, roster_id)
