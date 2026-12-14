"""`roster_room`: can this roster take an add right now?"""

from datetime import UTC, datetime

from nfl_mcp.ownership_tools import roster_room

LEAGUE = {"roster_positions": ["QB", "RB", "WR", "BN", "IR"],
          "settings": {"waiver_day_of_week": 3}}
ATH = {"1": {"full_name": "Burrow", "team_id": "CIN"}, "2": {"full_name": "Gibbs", "team_id": "DET"},
       "3": {"full_name": "Smith", "team_id": "PHI"}, "4": {"full_name": "Evans", "team_id": "SF"}}
GAMES = {"CIN": {"kickoff": "2026-12-13T18:00:00Z"}, "DET": {"kickoff": "2026-12-13T18:00:00Z"},
         "PHI": {"kickoff": "2026-12-13T18:00:00Z"}, "SF": {"kickoff": "2026-12-13T21:25:00Z"},
         "BUF": {"kickoff": "2026-12-15T01:15:00Z"}}


def test_a_late_player_can_still_be_dropped():
    now = datetime(2026, 12, 13, 19, 0, tzinfo=UTC)
    out = roster_room(LEAGUE, {"players": ["1", "2", "3", "4"]}, GAMES, now, ATH)
    assert out["can_add_now"] and out["droppable_now"] == ["Evans"]


def test_everyone_locked_waits_for_the_rollover():
    now = datetime(2026, 12, 13, 22, 0, tzinfo=UTC)
    out = roster_room(LEAGUE, {"players": ["1", "2", "3", "4"]}, GAMES, now, ATH)
    assert not out["can_add_now"] and out["open_spots"] == 0
    assert "locked" in out["note"] and "unlocks_at_local" in out


def test_an_open_spot_needs_no_drop():
    now = datetime(2026, 12, 13, 22, 0, tzinfo=UTC)
    out = roster_room(LEAGUE, {"players": ["1", "2", "3"]}, GAMES, now, ATH)
    assert out["can_add_now"] and out["open_spots"] == 1
