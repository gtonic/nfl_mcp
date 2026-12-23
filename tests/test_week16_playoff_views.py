"""Playoff weeks: risk mode without season odds, and the losers bracket
(week 16 2026, both of the reporter's leagues)."""

import pytest

from nfl_mcp import playoff_tools as pt
from nfl_mcp import risk_mode as rm


def _g(m, r, t1=None, t2=None, w=None, l=None, p=None, f1=None, f2=None):
    return {"m": m, "r": r, "t1": t1, "t2": t2, "w": w, "l": l,
            **({"p": p} if p else {}), **({"t1_from": f1} if f1 else {}),
            **({"t2_from": f2} if f2 else {})}


# Sleeper's raw losers brackets after week 15.
TOILET = [  # 10 teams, playoff_type 0; roster 2 lost 81.7-136.1 and is "w"
    _g(1, 1, 2, 3, w=2, l=3), _g(2, 1, 10, 6, w=6, l=10),
    _g(3, 2, 2, 6, p=1, f1={"w": 1}, f2={"w": 2}),
    _g(4, 2, 3, 10, p=3, f1={"l": 1}, f2={"l": 2})]
CONSOLATION = [  # 12 teams, playoff_type 1; roster 7 won 100.7-94.7 and is "w"
    _g(1, 1, 7, 6, w=7, l=6), _g(2, 1, 4, 3, w=4, l=3),
    _g(3, 2, 2, 7, f2={"w": 1}), _g(4, 2, 12, 4, f2={"w": 2}),
    _g(5, 2, 6, 3, p=5, f1={"l": 1}, f2={"l": 2}),
    _g(6, 3, p=1, f1={"w": 3}, f2={"w": 4}), _g(7, 3, p=3, f1={"l": 3}, f2={"l": 4})]
WINNERS = [_g(1, 1, 11, 5, w=11, l=5), _g(2, 1, 8, 1, w=8, l=1),
           _g(3, 2, 9, 11, f2={"w": 1}), _g(4, 2, 10, 8, f2={"w": 2}),
           _g(6, 3, p=1, f1={"w": 3}, f2={"w": 4})]


def _view(raw, kind, teams, me=None):
    return pt.losers_bracket_view(raw, {}, {}, 15, kind, 6, teams, me)


def _games(view):
    return {g["match"]: g for r in view["rounds"] for g in r["games"]}


def test_kind_from_playoff_type():
    assert pt.losers_bracket_kind({"playoff_type": 0}) == "toilet_bowl"
    assert pt.losers_bracket_kind({"playoff_type": 1}) == "consolation"
    assert pt.losers_bracket_kind({}) is None


def test_toilet_bowl_loser_advances_and_places_count_from_last():
    v = _view(TOILET, "toilet_bowl", 10, me=2)
    g = _games(v)
    assert g[1]["winner"]["roster_id"] == 3 and g[1]["loser"]["roster_id"] == 2
    assert g[1]["advances"]["roster_id"] == 2
    assert g[3]["places"] == [9, 10] and g[4]["places"] == [7, 8]
    assert v["my_status"] == "toilet_bowl"
    assert v["my_next"]["opponent"]["roster_id"] == 6 and v["my_next"]["week"] == 16


def test_toilet_bowl_sources_name_the_loser():
    raw = [_g(1, 1, 2, 3), _g(2, 1, 10, 6), _g(3, 2, p=1, f1={"w": 1}, f2={"w": 2})]
    assert _games(_view(raw, "toilet_bowl", 10))[3]["team1"]["from"].startswith("loser of match 1")


def test_consolation_places_follow_the_playoff_teams():
    v = _view(CONSOLATION, "consolation", 12, me=7)
    g = _games(v)
    assert g[1]["winner"]["roster_id"] == g[1]["advances"]["roster_id"] == 7
    assert [g[m]["placement"] for m in (6, 7, 5)] == [7, 9, 11]
    assert v["my_status"] == "consolation"
    assert v["my_next"]["round"] == 2 and v["my_next"]["opponent"]["roster_id"] == 2
    # A placement game is a next game here; a playoff team is not in it.
    assert _view(CONSOLATION, "consolation", 12, me=6)["my_next"]["places"] == [11, 12]
    assert _view(CONSOLATION, "consolation", 12, me=9)["my_status"] == "out"


def _patch_league(monkeypatch, playoff_type=1):
    from nfl_mcp import sleeper_tools

    async def league(_):
        return {"success": True, "league": {"season": "2026", "settings": {
            "playoff_teams": 6, "playoff_week_start": 15, "playoff_type": playoff_type}}}

    async def rosters(*_a, **_k):
        return {"blocking_error": None, "stale": False, "snapshot_age_seconds": 0,
                "warning": None, "rosters": [
                    {"roster_id": i, "owner_id": str(i),
                     "settings": {"wins": 14 - i, "losses": i, "fpts": 1500}}
                    for i in range(1, 13)]}

    async def users(_):
        return {"success": True, "users": []}

    async def bracket(_, kind="winners"):
        return {"success": True, "playoff_bracket": WINNERS if kind == "winners" else CONSOLATION}

    monkeypatch.setattr(pt, "get_league", league)
    monkeypatch.setattr(pt, "load_rosters", rosters)
    monkeypatch.setattr(pt, "get_league_users", users)
    monkeypatch.setattr(sleeper_tools, "get_playoff_bracket", bracket)


@pytest.mark.asyncio
async def test_odds_report_the_consolation_game(monkeypatch):
    _patch_league(monkeypatch)
    res = await pt.get_playoff_odds("L", current_week=16, my_roster_id=7)
    assert res["bracket"]["my_status"] == "consolation"
    assert res["bracket"]["my_next"]["opponent"]["roster_id"] == 2
    assert res["losers_bracket"]["kind"] == "consolation"
    # A playoff team keeps the winners-bracket semantics.
    res = await pt.get_playoff_odds("L", current_week=16, my_roster_id=5)
    assert res["bracket"]["my_status"] == "eliminated" and res["losers_bracket"] is None


@pytest.mark.asyncio
async def test_describe_bracket_needs_the_playoff_type(monkeypatch):
    _patch_league(monkeypatch)
    v = await pt.describe_bracket("L", "losers", 7)
    assert v["kind"] == "consolation" and v["my_status"] == "consolation"
    _patch_league(monkeypatch, playoff_type=None)
    assert await pt.describe_bracket("L", "losers", 7) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("complete", [True, False])
async def test_settled_odds_do_not_drive_the_risk_mode(monkeypatch, complete):
    async def odds(*_):
        return {"success": True, "regular_season_complete": complete,
                "odds": [{"roster_id": 7, "playoff_pct": 0.0}]}

    monkeypatch.setattr(rm, "_fetch_odds", odds)
    rm.clear_odds_cache()
    try:
        pct = await rm.playoff_pct_for("L", 7)
        assert pct == (None if complete else 0.0)
        assert rm.resolve("auto", None, pct)["risk_mode"] == (
            "neutral" if complete else "seek_variance")
        # With an opponent the matchup alone decides.
        assert rm.resolve("auto", 0.5, pct)["risk_mode"] == (
            "neutral" if complete else "seek_variance")
        assert rm.resolve("auto", 0.73, pct)["risk_mode"] == "protect_floor"
    finally:
        rm.clear_odds_cache()
