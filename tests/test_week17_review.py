"""Week 17 2026 review: availability news that outlived its game.

Monday of week 16, planning the week-17 final. Mike Evans had been ruled out
on Friday "for Sunday's game at Kansas City"; the game was played on Sunday,
ESPN had already moved him to Questionable, and the week-17 briefing still
priced him at P(plays) 0 and said to swap him out. Two things kept the note
alive: the weekly rollover retires availability flags only on Tuesday
morning, and the late-game planner filled the flags back in that the week-17
projection had correctly left out.
"""
from datetime import UTC, datetime, timedelta

from nfl_mcp import late_risk, news_signals

NOW = datetime(2026, 12, 28, 21, 45, tzinfo=UTC)            # Monday of week 16, evening
SF_KC = datetime(2026, 12, 27, 21, 25, tzinfo=UTC)          # Sunday, played
HOU_GAME = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)        # Sunday, played
MNF = datetime(2026, 12, 29, 1, 15, tzinfo=UTC)             # DET - NYG, still to come
RULED_OUT = "Evans (Achilles) has been ruled out for Sunday's game at Kansas City."


class _Db:
    """Week 16 with San Francisco's game over and Detroit's on Monday night."""
    db_path = "week16"

    def get_schedule_week_spans(self):
        return [{"season": 2026, "week": 15, "last_kickoff": "2026-12-22T01:15:00Z"},
                {"season": 2026, "week": 16, "last_kickoff": MNF.isoformat()},
                {"season": 2026, "week": 17, "last_kickoff": "2027-01-05T01:15:00Z"}]

    def get_week_kickoffs(self, season, week):
        return {
            15: {"SF": "2026-12-20T18:00:00Z", "DET": "2026-12-20T21:25:00Z"},
            16: {"SF": SF_KC.isoformat(), "KC": SF_KC.isoformat(), "HOU": HOU_GAME.isoformat(),
                 "DET": MNF.isoformat(), "NYG": MNF.isoformat()},
            17: {"SF": "2027-01-03T21:25:00Z"},
        }.get(week, {})


def _row(text, name="Mike Evans", team="SF", when=None):
    return {"player_name": name, "team_id": team, "injury_description": text,
            "date_reported": (when or SF_KC - timedelta(days=2)).isoformat()}


def _flags(index, name="Mike Evans", team="SF"):
    return [f["flag"] for f in news_signals.signals_for(index, name, team)]


class TestPlayedGames:
    def test_each_teams_latest_finished_game(self):
        played = news_signals.played_games(_Db(), NOW)
        assert played["SF"] == (SF_KC + news_signals.GAME_NEWS_SPAN, 16)
        # Detroit plays tonight: its last finished game is week 15's.
        assert played["DET"][1] == 15
        assert "NYG" not in played          # no finished game in the schedule read

    def test_no_schedule_is_no_cut_off(self):
        assert news_signals.played_games(None) == {}
        assert news_signals.played_games(object(), NOW) == {}

        class Broken(_Db):
            def get_week_kickoffs(self, season, week):
                raise RuntimeError("no table")
        assert news_signals.played_games(Broken(), NOW) == {}


class TestFlagsEndWithTheirGame:
    def _index(self, *rows, played=True):
        return news_signals.build_index(
            list(rows), NOW, week=16,
            played=news_signals.played_games(_Db(), NOW) if played else None)

    def test_ruled_out_for_a_game_since_played_is_history(self):
        assert _flags(self._index(_row(RULED_OUT))) == []
        # Without the schedule the weekly rollover is all there is, as before.
        assert _flags(self._index(_row(RULED_OUT), played=False)) == ["ruled_out"]

    def test_a_note_from_during_the_game_goes_with_it(self):
        text = "Evans (Achilles) is inactive for Sunday's game against the Chiefs."
        index = self._index(_row(text, when=SF_KC + timedelta(hours=1)))
        assert _flags(index) == []

    def test_a_note_written_after_the_game_is_about_the_next(self):
        text = "Evans (Achilles) is considered unlikely to play Sunday against the Eagles."
        index = self._index(_row(text, when=SF_KC + timedelta(hours=20)))
        assert _flags(index) == ["unlikely_to_play"]

    def test_a_later_week_named_before_the_game_is_kept(self):
        # Wednesday of week 17: the note from Sunday's game names the week it
        # is about, and so outlives both the rollover and the game.
        wednesday = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
        text = "Evans (Achilles) is not expected to play in Week 17 against the Eagles."
        rows = [_row(text, when=SF_KC + timedelta(hours=1))]
        played = news_signals.played_games(_Db(), wednesday)
        assert played["SF"][1] == 16
        index = news_signals.build_index(rows, wednesday, week=17, played=played)
        assert _flags(index) == ["unlikely_to_play"]

    def test_a_team_still_to_play_keeps_its_flags(self):
        text = "Gibbs (ankle) is expected to play Monday night against the Giants."
        index = self._index(_row(text, "Jahmyr Gibbs", "DET", MNF - timedelta(days=2)))
        assert _flags(index, "Jahmyr Gibbs", "DET") == ["expected_to_play"]

    def test_an_injury_during_the_game_stays_an_open_question(self):
        # "Questionable to return" is a designation the final report could not
        # carry: it is not about the game's availability, and is kept.
        text = "Marks (ankle) is questionable to return to Sunday's game."
        index = self._index(_row(text, "Woody Marks", "HOU", HOU_GAME + timedelta(hours=2)))
        assert _flags(index, "Woody Marks", "HOU") == ["designated"]

    def test_player_news_reads_the_schedule(self):
        class Db(_Db):
            def get_all_current_injuries(self):
                return [_row(RULED_OUT)]
        assert news_signals.player_news(Db(), "Mike Evans", "SF", NOW) == []


class TestLaterWeek:
    FLAGS = [{"flag": "ruled_out", "weight": 1.0}, {"flag": "practice_progress", "weight": 0.5},
             {"flag": "lead_role", "weight": 0.8}]

    def test_game_flags_are_left_out_for_a_later_week(self):
        assert [f["flag"] for f in news_signals.for_week(self.FLAGS, 17, 16)] == ["lead_role"]
        assert news_signals.for_week(self.FLAGS, 16, 16) == self.FLAGS
        assert news_signals.for_week(self.FLAGS, None, 16) == self.FLAGS
        assert news_signals.for_week(self.FLAGS, 17, None) == self.FLAGS
        assert news_signals.for_week(None, 17, 16) == []

    def test_the_planner_does_not_fill_them_back_in(self, monkeypatch):
        """The week-17 projection row came without "ruled out" (a week-16
        flag), and `attach_news` read the unfiltered index for every row
        without flags: P(plays) 0 and "swap_now" for the final."""
        monkeypatch.setattr(news_signals, "index_for", lambda db, rows: {"k": []})
        monkeypatch.setattr(news_signals, "signals_for", lambda index, name, team: self.FLAGS)
        monkeypatch.setattr(news_signals, "current_week", lambda db, now=None: 16)

        class Db:
            def get_all_current_injuries(self):
                return []
        starter = {"name": "Mike Evans", "team": "SF", "news_flags": []}
        later = late_risk.attach_news([starter], Db(), 17)[0]
        assert [f["flag"] for f in later["news_flags"]] == ["lead_role"]
        this = late_risk.attach_news([starter], Db(), 16)[0]
        assert [f["flag"] for f in this["news_flags"]] == ["ruled_out", "practice_progress",
                                                          "lead_role"]
        assert late_risk.attach_news([starter], Db())[0]["news_flags"] == self.FLAGS


# ---------------------------------------------------------------------------
# get_rosters / get_matchups: an answer a client can read
# ---------------------------------------------------------------------------

class _Athletes:
    ROWS = {
        "11604": {"id": "11604", "full_name": "Brock Bowers", "position": "TE", "team_id": "LV"},
        "9221": {"id": "9221", "full_name": "Jahmyr Gibbs", "position": "RB", "team_id": "DET"},
        "2449": {"id": "2449", "full_name": "Stefon Diggs", "position": "WR", "team_id": "NE"},
        "SF": {"id": "SF", "full_name": "", "first_name": "San Francisco", "last_name": "49ers",
               "position": "DEF", "team_id": "SF"},
    }

    def get_athletes_by_ids(self, ids):
        return {i: self.ROWS[i] for i in ids if i in self.ROWS}


def _enriched(ids):
    return [{"player_id": i, "full_name": None, "practice_days": ["x" * 300]} for i in ids]


def _matchup(roster_id, matchup_id, starters, bench, points):
    players = [*starters, *bench]
    return {"roster_id": roster_id, "matchup_id": matchup_id, "points": sum(points.values()),
            "custom_points": None, "players": players, "starters": starters,
            "starters_points": [points.get(p, 0.0) for p in starters],
            "players_points": points, "players_enriched": _enriched(players),
            "starters_enriched": _enriched(starters)}


MATCHUPS = {"success": True, "error": None, "week": 16, "count": 3, "stale": False, "matchups": [
    _matchup(1, 2, ["9221", "11604", "0", "SF"], ["2449"],
             {"9221": 21.4, "11604": 16.2, "SF": 11.0, "2449": 1.8}),
    _matchup(3, 1, ["777"], [], {"777": 4.0}),
    _matchup(8, 2, ["888"], ["999"], {"888": 9.5, "999": 3.0}),
]}
ROSTERS = {"success": True, "error": None, "count": 2, "rosters": [
    {"roster_id": 1, "owner_id": "u1", "co_owners": None, "metadata": {"streak": "3W"},
     "settings": {"wins": 11, "losses": 4, "waiver_position": 10},
     "players": ["9221", "11604", "2449", "SF", "555"], "starters": ["9221", "11604", "SF"],
     "reserve": ["555"], "taxi": None, "players_enriched": _enriched(["9221"]),
     "starters_enriched": _enriched(["9221"])},
    {"roster_id": 2, "owner_id": "u2", "settings": {"wins": 3}, "players": ["2449"],
     "starters": ["2449"], "reserve": None, "taxi": None},
]}


class TestLeagueViews:
    """Roster check, week 16 2026: `get_matchups` came back with 195,000 to
    340,000 characters and `get_rosters` with 280,000 -- every player twice
    with his practice week, usage and matchup, none with his team -- and the
    client could only take them as files."""

    def test_a_matchup_is_names_and_points(self):
        from nfl_mcp import league_views
        out = league_views.shape_matchups(MATCHUPS, _Athletes())
        assert out["detail"] == "compact" and out["count"] == 3 and out["week"] == 16
        mine = out["matchups"][0]
        assert set(mine) == {"roster_id", "matchup_id", "points", "starters", "bench"}
        assert mine["starters"][0] == {"player_id": "9221", "name": "Jahmyr Gibbs",
                                       "position": "RB", "team": "DET", "points": 21.4}
        # An empty slot keeps its place, a defense has a name and a team.
        assert mine["starters"][2]["empty_slot"] is True
        assert mine["starters"][3]["name"] == "San Francisco 49ers"
        assert mine["starters"][3]["team"] == "SF" and mine["starters"][3]["position"] == "DEF"
        assert mine["bench"] == [{"player_id": "2449", "name": "Stefon Diggs", "position": "WR",
                                  "team": "NE", "points": 1.8}]
        assert "players_enriched" not in str(out["matchups"])
        assert "roster_id" in out["detail_note"]

    def test_one_rosters_matchup_is_his_side_then_the_opponents(self):
        from nfl_mcp import league_views
        out = league_views.shape_matchups(MATCHUPS, _Athletes(), roster_id=8)
        assert [m["roster_id"] for m in out["matchups"]] == [8, 1] and out["count"] == 2
        full = league_views.shape_matchups(MATCHUPS, _Athletes(), roster_id=3, detail="full")
        assert [m["roster_id"] for m in full["matchups"]] == [3]
        assert "players_enriched" in full["matchups"][0] and "detail_note" not in full
        missing = league_views.shape_matchups(MATCHUPS, _Athletes(), roster_id=5)
        assert missing["success"] is False and "[1, 3, 8]" in missing["error"]

    def test_an_unknown_player_keeps_his_id(self):
        from nfl_mcp import league_views
        out = league_views.shape_matchups(MATCHUPS, None, roster_id=3)
        assert out["matchups"][0]["starters"] == [
            {"player_id": "777", "name": None, "position": None, "team": None, "points": 4.0}]
        # Without a database a defense is still its team.
        row = league_views.player_row("SF", {})
        assert row == {"player_id": "SF", "name": "SF D/ST", "position": "DEF", "team": "SF"}

    def test_a_roster_is_starters_bench_reserve(self):
        from nfl_mcp import league_views
        out = league_views.shape_rosters(ROSTERS, _Athletes())
        mine = out["rosters"][0]
        assert [p["name"] for p in mine["starters"]] == ["Jahmyr Gibbs", "Brock Bowers",
                                                         "San Francisco 49ers"]
        assert [p["player_id"] for p in mine["bench"]] == ["2449"]
        assert [p["player_id"] for p in mine["reserve"]] == ["555"] and mine["taxi"] == []
        assert mine["settings"]["waiver_position"] == 10 and mine["metadata"] == {"streak": "3W"}
        assert "co_owners" not in mine and "players_enriched" not in mine
        one = league_views.shape_rosters(ROSTERS, _Athletes(), roster_id=2, detail="full")
        assert one["count"] == 1 and one["rosters"][0]["players"] == ["2449"]
        assert league_views.shape_rosters(ROSTERS, _Athletes(), roster_id=9)["success"] is False

    def test_a_failed_read_is_passed_through(self):
        from nfl_mcp import league_views
        failed = {"success": False, "error": "timeout", "rosters": [], "count": 0}
        assert league_views.shape_rosters(failed, _Athletes()) is failed
        assert league_views.shape_matchups({"success": False, "matchups": []}, None)["success"] is False

    async def test_the_tools_default_to_the_compact_view(self, monkeypatch):
        from nfl_mcp import sleeper_tools
        from nfl_mcp.tools import _context, league

        async def _matchups(league_id, week):
            return MATCHUPS

        async def _rosters(league_id):
            return ROSTERS
        monkeypatch.setattr(sleeper_tools, "get_matchups", _matchups)
        monkeypatch.setattr(sleeper_tools, "get_rosters", _rosters)
        monkeypatch.setattr(_context, "get_db", lambda: _Athletes())
        out = await league.get_matchups("123", 16, roster_id=1)
        assert out["detail"] == "compact" and [m["roster_id"] for m in out["matchups"]] == [1, 8]
        assert len(str(out)) < len(str(MATCHUPS)) / 2
        full = await league.get_matchups("123", 16, detail="FULL")
        assert full["matchups"] == MATCHUPS["matchups"]
        bad = await league.get_matchups("123", 16, detail="tiny")
        assert bad["success"] is False and "compact, full" in bad["error"]
        rosters = await league.get_rosters("123", roster_id=1)
        assert rosters["count"] == 1 and rosters["rosters"][0]["starters"][0]["team"] == "DET"
        assert (await league.get_rosters("123", detail="tiny"))["success"] is False
