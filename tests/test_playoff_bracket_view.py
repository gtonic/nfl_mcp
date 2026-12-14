"""Bracket view and the finished last regular-season week (week 14 2026)."""

import pytest

from nfl_mcp import playoff_tools as pt

# Ropeway, after week 14 2026 (Sleeper's raw winners bracket).
BRACKET = [
    {"m": 1, "r": 1, "l": None, "w": None, "t1": 5, "t2": 9},
    {"m": 2, "r": 1, "l": None, "w": None, "t1": 8, "t2": 4},
    {"m": 3, "r": 2, "l": None, "w": None, "t1": 7, "t2": None, "t2_from": {"w": 1}},
    {"m": 4, "r": 2, "l": None, "w": None, "t1": 1, "t2": None, "t2_from": {"w": 2}},
    {"p": 5, "m": 5, "r": 2, "l": None, "w": None, "t1": None, "t2": None,
     "t2_from": {"l": 2}, "t1_from": {"l": 1}},
    {"p": 1, "m": 6, "r": 3, "l": None, "w": None, "t1": None, "t2": None,
     "t2_from": {"w": 4}, "t1_from": {"w": 3}},
    {"p": 3, "m": 7, "r": 3, "l": None, "w": None, "t1": None, "t2": None,
     "t2_from": {"l": 4}, "t1_from": {"l": 3}},
]
NAMES = {1: "gtonic", 4: "HoustonRoughneck", 5: "M4K0H", 7: "lukas91", 8: "LiztoWin",
         9: "maass"}
SEEDS = {7: 1, 1: 2, 4: 3, 5: 4, 9: 5, 8: 6}


def test_rounds_have_weeks_names_and_sources():
    v = pt.bracket_view(BRACKET, NAMES, SEEDS, 15, my_roster_id=1)
    assert [r["week"] for r in v["rounds"]] == [15, 16, 17]
    semi = next(g for g in v["rounds"][1]["games"] if g["match"] == 4)
    assert semi["team1"]["name"] == "gtonic" and semi["team1"]["seed"] == 2
    assert semi["team2"]["from"] == "winner of match 2 (LiztoWin vs HoustonRoughneck)"


def test_my_path_bye_then_semifinal():
    v = pt.bracket_view(BRACKET, NAMES, SEEDS, 15, my_roster_id=1)
    assert v["my_status"] == "bye"
    assert v["my_next"]["week"] == 16 and "LiztoWin" in v["my_next"]["opponent_from"]


def test_eliminated_and_out():
    lost = [dict(g) for g in BRACKET]
    lost[0].update(w=5, l=9)
    assert pt.bracket_view(lost, NAMES, SEEDS, 15, my_roster_id=9)["my_status"] == "eliminated"
    assert pt.bracket_view(BRACKET, NAMES, SEEDS, 15, my_roster_id=3)["my_status"] == "out"


def test_standings_seeds_by_wins_then_points():
    teams = [{"roster_id": 1, "wins": 9, "points": 1870}, {"roster_id": 4, "wins": 9, "points": 1675},
             {"roster_id": 7, "wins": 12, "points": 1700}]
    assert pt.standings_seeds(teams) == {7: 1, 1: 2, 4: 3}


class _DB:
    def __init__(self, done):
        self.done = done

    def get_week_game_states(self, season, week):
        return {"BUF": {"completed": self.done}, "GB": {"completed": True}}


@pytest.mark.asyncio
async def test_fold_finished_week(monkeypatch):
    async def matchups(league_id, week):
        return {"success": True, "matchups": [
            {"matchup_id": 1, "roster_id": 1, "points": 71.88},
            {"matchup_id": 1, "roster_id": 3, "points": 91.6}]}
    monkeypatch.setattr(pt, "get_matchups", matchups)
    teams = [{"roster_id": 1, "wins": 9, "points": 1798.0, "games": 13, "record": "9-4"},
             {"roster_id": 3, "wins": 5, "points": 1448.0, "games": 13, "record": "5-8"}]
    assert not await pt.fold_finished_week("L", 14, teams, _DB(False), 2026)
    assert teams[0]["record"] == "9-4"
    assert await pt.fold_finished_week("L", 14, teams, _DB(True), 2026)
    assert teams[0]["record"] == "9-5" and teams[1]["record"] == "6-8"
    assert teams[0]["games"] == 14 and teams[1]["wins"] == 6
