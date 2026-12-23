"""Smaller findings of the week-16 (2026) review, one class per fix."""
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nfl_mcp import (
    handcuff_tools,
    lineup_tools,
    opportunity_tools,
    ros,
    sleeper_tools,
    usage_trends,
)
from nfl_mcp import trade_market as tm
from nfl_mcp.database import NFLDatabase
from nfl_mcp.waiver_rules import daily_run_days, waiver_rules


class TestOpponentPricedWithInjuries:
    @pytest.mark.asyncio
    async def test_the_database_reaches_the_projection(self, monkeypatch):
        db = MagicMock()
        db.get_athletes_by_ids.return_value = {}
        project = AsyncMock(return_value={"projections": []})
        monkeypatch.setattr("nfl_mcp.projections.project_players", project)
        monkeypatch.setattr("nfl_mcp.game_clock.week_games", lambda *_a: {})
        monkeypatch.setattr(lineup_tools, "player_input", lambda _db, p, *_a: p)
        monkeypatch.setattr(lineup_tools, "load_opponent", AsyncMock(return_value={
            "roster": {"players": ["9"]},
            "players": [{"player_id": "9", "name": "Hurt Guy", "position": "WR",
                         "team": "BUF", "opponent": "MIA"}]}))
        matchups = [{"roster_id": 1, "matchup_id": 1, "starters": []},
                    {"roster_id": 2, "matchup_id": 1, "starters": ["9"]}]
        await lineup_tools._opponent_projection(
            {"roster_positions": ["WR"]}, "L", 1, matchups, 2026, 16, db)
        assert project.await_args.kwargs["db"] is db


def _log(pid, name, team="NYG", weeks=(1, 2)):
    return {"player_id": pid, "name": name, "position": "WR", "team": team,
            "games": [{"week": w, "team": team, "opponent": "DAL", "targets": 6.0,
                       "carries": 0.0} for w in weeks]}


class TestOpportunityNameMatch:
    LOGS = {e["player_id"]: e for e in (
        _log("a", "Gardner Minshew"), _log("b", "Mike Williams"),
        _log("c", "Mike Williams Jr."), _log("d", "Josh Allen"), _log("e", "Josh Allenby"))}

    def _names(self, query):
        return sorted(e["name"] for e in opportunity_tools.match_entries(self.LOGS, query))

    def test_a_team_code_is_nobody(self):
        assert self._names("MIN") == []
        assert self._names("  ") == []

    def test_an_exact_name_excludes_longer_ones(self):
        assert self._names("josh allen") == ["Josh Allen"]
        assert self._names("Mike Williams") == ["Mike Williams", "Mike Williams Jr."]

    def test_id_and_last_resort_substring(self):
        assert self._names("A") == ["Gardner Minshew"]
        assert self._names("minshew") == ["Gardner Minshew"]

    @pytest.mark.asyncio
    async def test_the_tool_names_what_it_could_not_match(self):
        with patch.object(opportunity_tools, "_fetch_game_logs", AsyncMock(return_value=self.LOGS)):
            out = await opportunity_tools.get_opportunity_projections(2026, 3, ["MIN", "Josh Allen"])
        assert out["unmatched"] == ["MIN"]
        assert out["count"] == 1


class TestHandcuffs:
    NOW = datetime.now(UTC)

    async def _run(self, monkeypatch, statuses=None, dropped=None):
        db = MagicMock()
        db.get_athletes_by_ids.return_value = {
            "s": {"id": "s", "full_name": "Star Back", "position": "RB", "team_id": "SF"}}
        db.get_athletes_by_team.return_value = [
            {"id": "h1", "full_name": "First Backup", "position": "RB"},
            {"id": "h2", "full_name": "Second Backup", "position": "RB"}]
        monkeypatch.setattr("nfl_mcp.injury_match.lookup_injury", lambda _db, name, _team: (
            {"status": statuses[name]} if name in (statuses or {}) else None))
        monkeypatch.setattr("nfl_mcp.week_context.current_season_week",
                            AsyncMock(return_value={"season": 2026, "week": 16}))
        monkeypatch.setattr("nfl_mcp.ownership_tools._timing_context", AsyncMock(return_value={
            "games": {"SF": {"kickoff": (self.NOW + timedelta(days=2)).isoformat()}},
            "drops": dropped or {}}))
        monkeypatch.setattr(sleeper_tools, "get_league", AsyncMock(return_value={
            "league": {"settings": {"waiver_clear_days": 2, "waiver_day_of_week": 2}}}))
        monkeypatch.setattr(sleeper_tools, "get_rosters", AsyncMock(return_value={
            "success": True, "rosters": [{"roster_id": 1, "players": ["s"]}]}))
        monkeypatch.setattr("nfl_mcp.nfl_tools.get_depth_chart", AsyncMock(return_value={
            "depth_chart": [{"position": "RB",
                             "players": ["Star Back", "First Backup", "Second Backup"]}]}))
        handcuff_tools.clear_depth_chart_cache()
        return await handcuff_tools.get_handcuff_map("L", 1, db=db)

    @pytest.mark.asyncio
    async def test_free_agent_is_addable_now(self, monkeypatch):
        out = await self._run(monkeypatch)
        assert out["priority_free_agents"][0]["handcuff"] == "First Backup"
        assert out["on_waivers"] == []

    @pytest.mark.asyncio
    async def test_on_waivers_is_a_claim_with_its_time(self, monkeypatch):
        out = await self._run(monkeypatch, dropped={"h1": self.NOW - timedelta(hours=2)})
        assert out["handcuffs"][0]["handcuff_status"] == "on_waivers"
        assert out["priority_free_agents"] == []
        assert out["on_waivers"][0]["clears_at_local"]
        assert "claim only" in out["message"]

    @pytest.mark.asyncio
    async def test_an_injured_backup_is_skipped(self, monkeypatch):
        out = await self._run(monkeypatch, statuses={"First Backup": "IR"})
        h = out["handcuffs"][0]
        assert h["handcuff"] == "Second Backup" and h["handcuff_player_id"] == "h2"
        assert h["skipped_injured"] == [{"player": "First Backup", "injury_status": "IR"}]

    @pytest.mark.asyncio
    async def test_a_questionable_backup_still_counts(self, monkeypatch):
        out = await self._run(monkeypatch, statuses={"First Backup": "Questionable"})
        assert out["handcuffs"][0]["handcuff"] == "First Backup"

    @pytest.mark.asyncio
    async def test_no_healthy_backup(self, monkeypatch):
        out = await self._run(monkeypatch, statuses={"First Backup": "IR", "Second Backup": "Out"})
        h = out["handcuffs"][0]
        assert h["handcuff"] is None and h["match"] == "no_healthy_backup"


class TestServedReserveMinimum:
    def test_conner_after_fourteen_weeks(self):
        n, why = ros.expected_absence("IR", None, "2026-12-27", placed_on=date(2026, 9, 16),
                                      today=date(2026, 12, 23))
        assert n == 1
        assert "minimum served, not activated yet" in why and "more week(s)" not in why

    def test_a_running_minimum_still_counts_down(self):
        n, why = ros.expected_absence("IR", None, None, placed_on=date(2026, 12, 9),
                                      today=date(2026, 12, 23))
        assert n == 2 and "2 more week(s)" in why


class TestUsageWindow:
    TEAMS = [f"T{i:02d}" for i in range(26)]

    def _logs(self, teams_in_week_15):
        return {t: _log(t, f"Man {t}", team=t,
                        weeks=(13, 14, 15) if i < teams_in_week_15 else (13, 14))
                for i, t in enumerate(self.TEAMS)}

    def test_sunday_games_move_the_window(self):
        assert usage_trends._last_logged_week(self._logs(24), 15) == 15
        # Thursday's and Saturday's games alone do not.
        assert usage_trends._last_logged_week(self._logs(6), 15) == 14
        assert usage_trends._last_logged_week(self._logs(24), 16) == 15

    @pytest.mark.asyncio
    async def test_a_monday_night_player_has_not_missed_the_week(self):
        with patch.object(opportunity_tools, "_fetch_game_logs",
                          AsyncMock(return_value=self._logs(24))), \
             patch.object(usage_trends, "_fetch_week_stats", AsyncMock(return_value={})), \
             patch.object(usage_trends, "resolve_season_week",
                          AsyncMock(return_value=(2026, 15, True))), \
             patch.object(usage_trends, "week_schedule",
                          lambda *_a: dict.fromkeys(self.TEAMS, "X")):
            out = await usage_trends.get_usage_trends(
                player_names=["Man T00", "Man T25"], weeks=2, db=None)
        assert out["window"] == [14, 15]
        last = {p["player"]: (p["weeks"][-1]["status"], p["flags"]) for p in out["players"]}
        assert last["Man T00"][0] == "played"
        assert last["Man T25"][0] == "not_played_yet"
        assert not any("week 15" in f for f in last["Man T25"][1])


class TestInjuryChangeText:
    @pytest.fixture
    def db(self, tmp_path):
        return NFLDatabase(str(tmp_path / "t.db"))

    def _report(self, db, status, text):
        db.upsert_injuries([{"player_id": "1", "player_name": "Joe Burrow", "team_id": "CIN",
                             "position": "QB", "injury_status": status,
                             "injury_description": text, "sources": ["ESPN"]}])

    def test_each_change_keeps_its_own_text(self, db):
        self._report(db, "Questionable", "Limited on Thursday with a ribs injury.")
        self._report(db, "Active", "Good to go for Sunday.")
        self._report(db, "Questionable", "questionable")
        self._report(db, "Questionable", "Limited in Tuesday's walkthrough.")
        rows = db.get_injury_status_changes(since="2000-01-01")
        assert [(r["injury_status"], r["injury_description"]) for r in rows] == [
            ("Questionable", None),   # the bare status word is not a description
            ("Active", "Good to go for Sunday."),
            ("Questionable", "Limited on Thursday with a ribs injury."),
        ]


class TestTradeMarketAfterDeadline:
    @pytest.mark.asyncio
    async def test_no_partners_and_no_counters(self, monkeypatch):
        from nfl_mcp import trade_finder_tools
        from tests.test_risk_mode_and_trade_market import _league

        ctx = _league()
        ctx["league"] = {**ctx["league"], "settings": {"trade_deadline": 11}}
        ctx["week"] = 16
        monkeypatch.setattr(tm, "build_context", AsyncMock(return_value=ctx))
        monkeypatch.setattr(trade_finder_tools, "find_trade_targets",
                            AsyncMock(return_value={"proposals": []}))
        out = await tm.get_trade_market("L", 1, offer={
            "partner_roster_id": 2, "you_give": ["w2"], "you_get": ["w5"]})
        assert out["success"] and out["partners"] == []
        assert out["trade_deadline"]["passed"] is True
        assert "has passed" in out["message"] and "has passed" in out["counter_offers"]["error"]


class TestDailyWaiverDays:
    def test_the_league_that_was_observed(self):
        settings = {"daily_waivers": 1, "daily_waivers_days": 1372, "waiver_day_of_week": 2}
        days = ["Wednesday", "Thursday", "Friday", "Saturday"]
        assert daily_run_days(settings) == days
        rules = waiver_rules({"settings": settings})
        assert rules["daily_run_days"] == days
        assert "Wednesday, Thursday, Friday, Saturday" in rules["note"]

    def test_all_days_off_and_unreadable(self):
        assert len(daily_run_days({"daily_waivers": 1, "daily_waivers_days": 5461})) == 7
        assert daily_run_days({"daily_waivers": 0, "daily_waivers_days": 5461}) is None
        for bad in (None, 0, -1, 4 ** 7, "1372", True):
            assert daily_run_days({"daily_waivers": 1, "daily_waivers_days": bad}) is None


class TestTrendingWithoutRaw:
    @pytest.mark.asyncio
    async def test_raw_record_is_dropped_and_team_still_resolved(self, monkeypatch):
        db = MagicMock()
        db.search_athletes_by_name.return_value = [{"id": "1"}]
        db.get_athlete_by_id.return_value = {
            "id": "1", "full_name": "Emanuel Wilson", "position": "RB", "team_id": None,
            "raw": '{"team": "SEA"}'}
        response = MagicMock()
        response.json.return_value = [{"player_id": "1", "count": 5}]
        client = MagicMock()
        client.__aenter__ = AsyncMock(return_value=client)
        client.__aexit__ = AsyncMock(return_value=False)
        client.get = AsyncMock(return_value=response)
        monkeypatch.setattr(sleeper_tools, "create_http_client", lambda *_a, **_k: client)
        monkeypatch.setattr("nfl_mcp.nfl_tools.get_current_season_and_week",
                            AsyncMock(return_value=(2026, 16)))
        monkeypatch.setattr(sleeper_tools, "_enrich_usage_and_opponent",
                            lambda *_a: {"snap_pct": 45.0})
        out = await sleeper_tools.get_trending_players(db, "add", 24, 5)
        player = out["trending_players"][0]
        assert player["team"] == "SEA"
        assert "raw" not in player["enriched"]
        assert player["enriched"]["snap_pct"] == 45.0
