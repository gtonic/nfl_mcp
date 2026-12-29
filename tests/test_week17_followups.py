"""Three things the second roster check of week 17 2026 left open.

- Woody Marks hurt an ankle before halftime on Thursday, came back for the
  second half and carried 17 times. Sleeper kept the "Questionable" it had
  set while he was questionable to return, and four days later the week-17
  projection still discounted him by a fifth.
- The briefing's plan for Mike Evans (Q) named Harrison Wallace III as the
  claim to make; `get_waiver_targets` for the same roster did not list
  Wallace, because he beat nobody who was starting.
- That plan listed the claims without saying what one was worth against
  keeping, swapping or waiting (`tests/test_late_risk.py::TestWaiverClaims`).
"""
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nfl_mcp import briefing_tools, late_risk, news_signals, status_carryover, waiver_target_tools
from nfl_mcp.database import NFLDatabase
from nfl_mcp.injury_match import carry_window, designation_cleared_by, resolve_injury
from nfl_mcp.waiver_rules import COVER_MEDIUM_GAIN, horizon_worth
from tests.test_week_boundary_fixes import MONDAY, SUNDAY_10, _athlete, _db

# -- A: back in the game he was hurt in ---------------------------------------

BACK = "Marks (ankle) has returned to Thursday's game in Philadelphia, Aaron Wilson of KPRC 2 Houston reports."


def _found(text):
    return {(h["flag"], bool(h.get("conditional"))) for h in news_signals.classify(text, owner="smith")}


class TestReturnAndExitNotes:
    @pytest.mark.parametrize("text", [
        BACK,
        "Richardson (left elbow) returned to Saturday's game against the Bengals, James Boyd of The Athletic reports.",
        "Smith (knee) was cleared to return to Sunday's game against the Bears.",
        "Smith left in the second quarter with a shoulder injury but returned in the third quarter.",
        "Smith (hamstring) re-entered the game on the next series.",
        "Smith (concussion) was evaluated and is back in the game.",
        # An exit he came back from is no exit.
        "Smith was carted off in the first quarter, but was cleared to return and finished the game.",
    ])
    def test_a_return_to_the_game(self, text):
        assert _found(text) == {("returned_to_game", False)}

    @pytest.mark.parametrize("text", [
        # A return from an absence, to practice, from a list: not to a game.
        "Smith (ankle) was cleared to return Sunday from a two-game absence.",
        "Smith (ankle) was able to return to a limited showing in Friday's practice.",
        "Smith returned to practice Wednesday.",
        "Smith returned from injured reserve last week.",
        "Smith may have re-entered the game had it been closer.",
        "Marks (ankle) is questionable to return to Thursday's game in Philadelphia.",
        # Undone in the same sentence.
        "Smith (knee) re-entered the game but was pulled after one series and later ruled out.",
        "Smith (ankle) returned in the third quarter but then left the game for good.",
    ])
    def test_not_a_return_to_the_game(self, text):
        assert "returned_to_game" not in {flag for flag, _ in _found(text)}

    @pytest.mark.parametrize("text", [
        "Smith (knee) has been ruled out for the remainder of Sunday's game against the Bears.",
        "Smith (hamstring) will not return to Sunday's game.",
        "Smith (ankle) did not return after leaving in the second quarter.",
        "Smith (ankle) returned in the third quarter but then left the game for good.",
        "Smith was carted off the field in the third quarter.",
    ])
    def test_an_exit_for_good(self, text):
        assert _found(text) == {("left_game", False)}

    @pytest.mark.parametrize("text", [
        "Smith did not return a kickoff in Sunday's win.",
        "Smith (calf) is not expected to return until late December.",
    ])
    def test_not_an_exit(self, text):
        assert _found(text) == set()

    def test_a_condition_is_marked(self):
        assert _found("If Smith is unable to return, Jones would take over.") == {("left_game", True)}


KICKOFF = datetime(2026, 12, 25, 1, 15, tzinfo=UTC)   # HOU at PHI, Thursday night


def _flag(name, after, **extra):
    return {"flag": name, "date_reported": (KICKOFF + timedelta(minutes=after)).isoformat(), **extra}


class TestReturnedInGame:
    def test_a_return_note_from_that_game(self):
        flags = [_flag("designated", 100), _flag("returned_to_game", 125)]
        assert news_signals.returned_in_game(flags, KICKOFF) is True
        assert news_signals.returned_in_game(flags, KICKOFF.isoformat()) is True

    def test_a_return_note_from_an_earlier_game_says_nothing(self):
        assert news_signals.returned_in_game([_flag("returned_to_game", -7 * 24 * 60)], KICKOFF) is False
        assert news_signals.returned_in_game([_flag("returned_to_game", 125)], None) is False
        assert news_signals.returned_in_game([], KICKOFF) is False

    @pytest.mark.parametrize("later", ["game_time_decision", "designated", "week_to_week",
                                       "left_game", "ruled_out"])
    def test_a_doubt_reported_after_it_keeps_the_question(self, later):
        flags = [_flag("returned_to_game", 125), _flag(later, 3 * 24 * 60)]
        assert news_signals.returned_in_game(flags, KICKOFF) is False

    def test_leaving_again_in_the_same_note_undoes_it(self):
        flags = [_flag("returned_to_game", 125), _flag("left_game", 125)]
        assert news_signals.returned_in_game(flags, KICKOFF) is False

    def test_a_hypothetical_return_does_not_count(self):
        assert news_signals.returned_in_game(
            [_flag("returned_to_game", 125, conditional=True)], KICKOFF) is False


class TestDesignationClearedByTheReturn:
    """KC played on Sunday of week 10 and has no practice report of week 11
    yet (`tests/test_week_boundary_fixes.py`)."""
    BACK_IN = [{"flag": "returned_to_game", "date_reported": "2026-11-15T20:10Z"}]

    def _index(self, reports=()):
        return status_carryover.injury_index(_db(reports=list(reports)), now=MONDAY)

    def test_the_window_is_the_teams(self):
        window = carry_window(self._index(), "KC")
        assert window["last_kickoff"].startswith(SUNDAY_10[:16]) and not window.get("ahead")
        assert carry_window(self._index(), "LAC") is None      # plays Monday night
        assert carry_window({}, "KC") is None                  # a plain index carries none

    def test_cleared_inside_the_window_only(self):
        window = carry_window(self._index(), "KC")
        assert designation_cleared_by("Questionable", None, None, self.BACK_IN, window) \
            == "returned_in_game"
        assert designation_cleared_by("Questionable", None, None, self.BACK_IN) is None
        assert designation_cleared_by("Questionable", None, None, self.BACK_IN,
                                      {**window, "ahead": True}) is None
        # The report's own designation still speaks; Out is no "questionable to return".
        assert designation_cleared_by("Questionable", "Questionable", None, self.BACK_IN, window) is None
        assert designation_cleared_by("Out", None, None, self.BACK_IN, window) is None

    def test_marks_is_healthy_for_the_next_game(self):
        row = _athlete("Woody Marks", "KC", "Questionable")
        assert resolve_injury(row, self._index(), "KC")["status"] == "Questionable"
        assert resolve_injury(row, self._index(), "KC", self.BACK_IN) is None

    def test_an_active_report_row_does_not_stand_in_the_way(self):
        index = self._index([{"team_id": "KC", "player_name": "Woody Marks",
                              "injury_status": "Active", "game_status": "Active"}])
        assert resolve_injury(_athlete("Woody Marks", "KC", "Questionable"), index, "KC",
                              self.BACK_IN) is None

    def test_a_carried_out_stays_an_open_question(self):
        # Out through the game: the return note of an earlier scare changes nothing.
        got = resolve_injury(_athlete("Woody Marks", "KC", "Out"), self._index(), "KC", self.BACK_IN)
        assert got["status"] == status_carryover.CARRIED_STATUS

    def test_a_team_still_to_play_keeps_its_designation(self):
        row = _athlete("Ladd McConkey", "LAC", "Questionable")
        assert resolve_injury(row, self._index(), "LAC", self.BACK_IN)["status"] == "Questionable"

    def test_the_briefing_says_why_he_is_healthy(self, monkeypatch):
        monkeypatch.setattr(briefing_tools, "status_news", lambda *a, **k: self.BACK_IN)
        monkeypatch.setattr(briefing_tools, "final_report_for", lambda *a, **k: None)
        rows = {"p1": _athlete("Woody Marks", "KC", "Questionable")}
        player = briefing_tools._build_player("p1", rows, {"KC": "LV"}, {}, {}, self._index())
        assert "injury" not in player
        assert player["designation_cleared"] == {"sleeper_status": "Questionable",
                                                 "basis": "returned_in_game"}


# -- C: the waiver list carries the cover claims ------------------------------

class TestCoverWorth:
    def test_cover_counts_on_the_weeks_side_with_the_planners_bar(self):
        assert COVER_MEDIUM_GAIN == late_risk.CLAIM_MARGIN
        got = horizon_worth(0.0, 0.0, 1, cover_gain=1.1)
        assert got["worth"] == "medium" and got["driven_by"] == "cover"
        assert got["cover_worth"] == "medium" and got["week_worth"] == "low"
        assert got["this_week_only"] is True
        assert horizon_worth(0.0, 0.0, 1, cover_gain=0.3)["worth"] == "low"
        assert horizon_worth(0.0, None, None, cover_gain=3.0)["worth"] == "high"

    def test_a_lineup_gain_worth_as_much_still_drives(self):
        got = horizon_worth(3.2, 0.0, 1, cover_gain=1.1)
        assert got["worth"] == "high" and got["driven_by"] == "this_week"

    def test_no_cover_no_cover_fields(self):
        assert "cover_gain" not in horizon_worth(2.0, 4.0, 4)


TUESDAY = datetime(2026, 9, 22, 12, 0, tzinfo=UTC)      # before Wednesday's waiver run
LAST_SUNDAY = "2026-09-20T17:00Z"
SUNDAY = "2026-09-27T17:00Z"
MONDAY_NIGHT = "2026-09-29T00:15Z"


def _player(pid, name, position, team, injury_status=None):
    return pid, {"player_id": pid, "full_name": name, "position": position, "team": team,
                 "status": "Active", "injury_status": injury_status}


@pytest.fixture
def league_db(monkeypatch):
    """My WR1 (Q) plays Monday night; the free agents are on waivers until
    Wednesday's run, one in the other Monday game, one on Sunday."""
    with tempfile.TemporaryDirectory() as tmp:
        database = NFLDatabase(str(Path(tmp) / "t.db"))
        database.upsert_athletes(dict([
            _player("m1", "Hurt Starter", "WR", "BUF", injury_status="Questionable"),
            _player("m2", "Second WR", "WR", "NYJ"),
            _player("m3", "My RB", "RB", "NYJ"),
            _player("f1", "Monday WR", "WR", "CAR"),
            _player("f2", "Sunday WR", "WR", "SF"),
        ]))
        games = (("BUF", "KC"), ("NYJ", "SF"), ("DET", "CAR"))
        kick = {"BUF": MONDAY_NIGHT, "DET": MONDAY_NIGHT, "NYJ": SUNDAY}
        database.upsert_schedule_games([
            {"season": 2026, "week": week, "team": t, "opponent": o, "is_home": h,
             "kickoff": LAST_SUNDAY if week == 2 else kick[home]}
            for week in (2, 3) for home, away in games
            for t, o, h in ((home, away, 1), (away, home, 0))
        ])
        monkeypatch.setattr(waiver_target_tools, "get_shared_db", lambda *a, **k: database)
        yield database


def _stub(monkeypatch, points, m1_status="Questionable"):
    from nfl_mcp import projections, sleeper_tools

    async def _state():
        return {"nfl_state": {"week": 3, "season": 2026}}

    async def _league(_):
        return {"league": {
            "league_id": "L1", "name": "Test", "total_rosters": 10,
            "scoring_settings": {"rec": 0.5},
            "roster_positions": ["RB", "WR", "WR", "BN", "BN"],
            "settings": {"waiver_type": 0, "playoff_week_start": 15},
        }}

    async def _rosters(_):
        return {"rosters": [{"roster_id": 7, "owner_id": "me", "players": ["m1", "m2", "m3"],
                             "starters": [], "settings": {"waiver_position": 10}}]}

    async def _none(*a, **k):
        return {"trending_players": [], "transactions": []}

    async def _project(players, **kwargs):
        return {"projections": [
            {"player": p["name"], "position": p["position"], "team": p["team"],
             "opponent": p["opponent"], "projected_points": points.get(p["name"], 5.0),
             "floor": 1.0, "ceiling": 20.0, "confidence": 70,
             "breakdown": {"base_source": "opportunity"}}
            for p in players
        ]}

    class _NoValues:
        async def get_values(self, *a, **k):
            return {"list": []}

        def lookup(self, *a, **k):
            return None

    monkeypatch.setattr(sleeper_tools, "get_nfl_state", _state)
    monkeypatch.setattr(sleeper_tools, "get_league", _league)
    monkeypatch.setattr(sleeper_tools, "get_rosters", _rosters)
    monkeypatch.setattr(sleeper_tools, "get_trending_players", _none)
    monkeypatch.setattr(sleeper_tools, "get_transactions", _none)
    monkeypatch.setattr(waiver_target_tools, "get_values_service", lambda db=None: _NoValues())
    monkeypatch.setattr(projections, "project_players", _project)
    monkeypatch.setattr(waiver_target_tools, "_now", lambda: TUESDAY)


POINTS = {"Hurt Starter": 12.0, "Second WR": 9.0, "My RB": 10.0, "Monday WR": 7.0, "Sunday WR": 6.0}


class TestWaiverTargetsCover:
    @pytest.mark.asyncio
    async def test_the_fallback_for_a_questionable_starter_is_a_claim(self, league_db, monkeypatch):
        _stub(monkeypatch, POINTS)
        out = await waiver_target_tools.get_waiver_targets("L1", roster_id=7)
        assert out["success"] is True
        # Neither free agent beats a starter; one is still unlocked when the
        # starter's inactives come out and takes his slot if he is ruled out.
        target = out["targets"][0]
        assert target["name"] == "Monday WR" and target["upgrade_points"] == 0.0
        assert target["verdict"] == "cover"
        cover = target["covers"]
        assert cover["player"] == "Hurt Starter" and cover["role"] == "fallback"
        assert cover["play_probability"] == 0.68
        assert cover["gain"] >= COVER_MEDIUM_GAIN
        assert cover["expected_points"] == round(12.0 + cover["gain"], 1)
        assert cover["enter_by_local"] == target["waiver_timing"]["claim_processes_at_local"]
        assert target["rank_score"] == cover["gain"]
        assert target["claim_worth"]["driven_by"] == "cover"
        # Last in a rolling order: the claim costs nothing.
        assert target["waiver_strategy"]["recommendation"] == "claim_now"
        assert out["claims_worth_making"] == 1
        assert "1 worth a claim (1 as cover for Hurt Starter)" in out["message"]
        # The one who locks on Sunday would have to start over him outright.
        assert all(t["name"] != "Sunday WR" for t in out["targets"])

    @pytest.mark.asyncio
    async def test_a_healthy_lineup_has_nothing_to_cover(self, monkeypatch):
        with tempfile.TemporaryDirectory() as tmp:
            database = NFLDatabase(str(Path(tmp) / "t.db"))
            database.upsert_athletes(dict([
                _player("m1", "Hurt Starter", "WR", "BUF"), _player("m2", "Second WR", "WR", "NYJ"),
                _player("m3", "My RB", "RB", "NYJ"), _player("f1", "Monday WR", "WR", "CAR"),
            ]))
            database.upsert_schedule_games([
                {"season": 2026, "week": week, "team": t, "opponent": o, "is_home": h,
                 "kickoff": LAST_SUNDAY if week == 2 else MONDAY_NIGHT}
                for week in (2, 3)
                for t, o, h in (("BUF", "KC", 1), ("KC", "BUF", 0), ("NYJ", "SF", 1), ("SF", "NYJ", 0),
                                ("DET", "CAR", 1), ("CAR", "DET", 0))
            ])
            monkeypatch.setattr(waiver_target_tools, "get_shared_db", lambda *a, **k: database)
            _stub(monkeypatch, POINTS)
            out = await waiver_target_tools.get_waiver_targets("L1", roster_id=7)
        assert out["targets"] == [] and out["claims_worth_making"] == 0

    @pytest.mark.asyncio
    async def test_a_failing_planner_leaves_the_list_as_it_was(self, league_db, monkeypatch):
        _stub(monkeypatch, POINTS)

        async def boom(*a, **k):
            raise RuntimeError("planner down")

        monkeypatch.setattr(waiver_target_tools, "_cover_claims", boom)
        out = await waiver_target_tools.get_waiver_targets("L1", roster_id=7)
        assert out["success"] is True and out["targets"] == []


class TestPlannerTakesTheProjectedPool:
    GAMES = {"BUF": {"kickoff": MONDAY_NIGHT}, "CAR": {"kickoff": MONDAY_NIGHT},
             "SF": {"kickoff": SUNDAY}}
    PREVIOUS = {"CAR": {"kickoff": LAST_SUNDAY}, "SF": {"kickoff": LAST_SUNDAY}}
    LEAGUE = {"league_id": "L1", "settings": {"waiver_type": 0}, "roster_positions": ["WR", "BN"]}

    def _rows(self, now):
        proj = [{"player": "Monday WR", "position": "WR", "team": "CAR", "projected_points": 7.0},
                {"player": "Sunday WR", "position": "WR", "team": "SF", "projected_points": 6.0}]
        inputs = [{"name": "Monday WR", "team": "CAR", "player_id": "f1"},
                  {"name": "Sunday WR", "team": "SF", "player_id": "f2"}]
        return late_risk.free_agent_rows(proj, inputs, self.GAMES, self.PREVIOUS, {}, self.LEAGUE, now)

    def test_on_waivers_until_the_run_then_instant(self):
        claims = self._rows(TUESDAY)
        assert [r["name"] for r in claims] == ["Monday WR", "Sunday WR"]
        assert all(r["claim"]["processes_at"] for r in claims) and claims[0]["player_id"] == "f1"
        after_the_run = self._rows(TUESDAY + timedelta(days=2))
        assert all("claim" not in r for r in after_the_run)

    @pytest.mark.asyncio
    async def test_build_block_does_not_read_the_pool_again(self, monkeypatch):
        async def never(*a, **k):
            raise AssertionError("the free agents were handed in")

        monkeypatch.setattr(late_risk, "free_agent_options", never)
        starter = {"name": "Hurt Starter", "player_id": "m1", "position": "WR", "team": "BUF",
                   "slot": "WR", "projected_points": 12.0, "injury_status": "Questionable",
                   "kickoff": MONDAY_NIGHT, "locked": False, "news_flags": []}
        block = await late_risk.build_block(
            [starter], [], league=self.LEAGUE, rosters=[], mine={"players": ["m1"]}, db=None,
            season=2026, week=3, now=TUESDAY, free_agents=self._rows(TUESDAY))
        plan = block["at_risk"][0]
        assert plan["claim"]["player"] == "Monday WR" and plan["claim"]["role"] == "fallback"
        assert plan["waiver_claims"][0]["player"] == "Monday WR"
