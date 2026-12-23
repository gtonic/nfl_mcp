"""Week 16 2026: a later week read with this week's designations, the
defense for next week nobody was told about, and drops near the season's end."""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from nfl_mcp import projections, status_carryover
from nfl_mcp import waiver_target_tools as wt
from nfl_mcp.injury_match import lookup_injury

NOW = datetime(2026, 12, 23, 18, 0, tzinfo=UTC)
KICKS = {15: {"CIN": "2026-12-20T18:00:00Z"}, 16: {"CIN": "2026-12-26T21:30:00Z"},
         17: {"CIN": "2027-01-03T18:00:00Z"}}


class DB:
    def __init__(self, sleeper=None, report=None):
        self.sleeper, self.report = sleeper, report

    def get_week_kickoffs(self, season, week):
        return KICKS.get(week, {})

    def find_player_injury(self, name, team, max_age_hours=None):
        return self.report

    def search_athletes_by_name(self, name, limit=10):
        return [{"id": "1", "full_name": name, "team_id": "CIN",
                 "raw": {"injury_status": self.sleeper}}]


def _report(status, **kw):
    return {"player_name": "Joe Burrow", "team_id": "CIN", "injury_status": status, **kw}


def _status(db, week):
    windows = status_carryover.ahead_teams(db, 2026, week, NOW)
    return (lookup_injury(db, "Joe Burrow", "CIN", windows) or {}).get("status")


@pytest.mark.parametrize("sleeper,report,this_week,next_week", [
    ("Questionable", _report("Questionable"), "Questionable", None),
    ("Questionable", None, "Questionable", None),
    ("Out", _report("Out", return_date="2027-01-01"), "Out", "Questionable"),
    ("Out", _report("Out", return_date="2027-02-01"), "Out", "Out"),
    ("Out", _report("Out"), "Out", "Out"),  # nothing says he is back
    ("IR", _report("Injured Reserve"), "IR", "IR"),
])
def test_a_designation_is_about_the_next_game_only(sleeper, report, this_week, next_week):
    db = DB(sleeper, report)
    assert projections.availability(_status(db, 16)) == projections.availability(this_week)
    assert projections.availability(_status(db, 17)) == projections.availability(next_week)


def test_no_window_without_a_game_in_between():
    assert status_carryover.ahead_teams(DB(), 2026, 16, NOW) == {}
    assert set(status_carryover.ahead_teams(DB(), 2026, 17, NOW)) == {"CIN"}


def test_a_doubtful_starter_leaves_his_volume():
    depth = {("TB", "RB"): [{"name": "Irving", "position_rank": 10}, {"name": "Tucker", "position_rank": 40}]}
    for status, ahead in (("Doubtful", ["Irving"]), ("Questionable", []), ("Out", ["Irving"])):
        assert projections._starters_ahead(
            depth, "TB", "RB", 40, lambda n, t, s=status: s if n == "Irving" else None) == ahead


SLOTS = {"RB": 1, "DEF": 1}


def _p(pid, pos, weekly, value=None, **kw):
    return {"player_id": pid, "name": pid, "position": pos, "team": pid, "value": value,
            "projected_points": weekly.get(16, 0.0), "ros_weekly": weekly,
            "ros_total": sum(weekly.values()), **kw}


ROSTER = [_p("Gibbs", "RB", {16: 20.0, 17: 20.0}, 9000), _p("MIN", "DEF", {16: 9.0, 17: 8.4}),
          _p("Name", "RB", {16: 5.0, 17: 5.0}, 4000), _p("Cover", "RB", {16: 5.0, 17: 21.0}, 100)]


def test_the_last_weeks_drop_ignores_market_value():
    short = wt._droppable(ROSTER, SLOTS, set(), 2)
    assert [d["name"] for d in short] == ["Name", "Cover"]
    assert [d["lineup_loss"] for d in short] == [0.0, 1.0]


def _pool(pid, weekly, instant=True):
    return {**_p(pid, "DEF", weekly), "kickoff": "2026-12-27T21:25:00Z",
            "kickoff_local": "2026-12-27T22:25:00+01:00", "waiver_timing": {"instant_add": instant}}


async def test_next_week_defense_is_listed_with_its_lock():
    pool = [_pool("SF", {16: 5.0, 17: 11.5}), _pool("NYJ", {16: 5.0, 17: 9.0}),
            _pool("BUF", {16: 5.0, 17: 12.0}, instant=False)]
    with patch.object(wt, "_attach_ros", AsyncMock(return_value=True)):
        rows = await wt._next_week_stashes(
            pool, ROSTER, SLOTS, {}, 2026, 16, None, set_starters={"Gibbs", "MIN"}, open_spots=0,
            locked_ids=set(), teamless=[], weeks_left=2)
    (row,) = rows  # NYJ gains too little, BUF is on waivers already
    assert (row["name"], row["gain_next_week"], row["drop"]["name"]) == ("SF", 3.1, "Name")
    assert row["add_by_local"].startswith("2026-12-27T22:25")


async def test_a_later_weeks_move_spares_this_weeks_lineup():
    """Week 17 seen from week 16: "add SF, drop Sean Tucker", a week-16 starter."""
    now_points = {"Gibbs": 20.0, "Tucker": 21.0}

    async def attach(rows, *_a, **_k):
        for r in rows:
            r["ros_weekly"] = {16: now_points[r["player_id"]]}
        return True

    mine = [_p("Gibbs", "RB", {17: 20.0}), _p("Tucker", "RB", {17: 5.0})]
    with patch.object(wt, "_attach_ros", attach), \
            patch("nfl_mcp.news_signals.current_week", return_value=16):
        assert await wt._needed_before(mine, SLOTS, {}, 2026, 17, object()) == {"Tucker"}
        assert await wt._needed_before(mine, SLOTS, {}, 2026, 16, object()) == set()
