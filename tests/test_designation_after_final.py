"""A Sleeper designation added after the team's final report (Saturday) is
not cleared by it: Pat Freiermuth, week 10 2026."""

import json
from datetime import UTC, datetime

from nfl_mcp.injury_match import designation_cleared_by, sleeper_updated_at

FINAL_FRI = {"date": "2026-11-13", "listed": False, "game_status": None}


def _row(ms):
    return {"raw": json.dumps({"injury_status": "Questionable", "news_updated": ms})}


def test_saturday_addition_survives_fridays_report():
    sat = int(datetime(2026, 11, 14, 17, 0, tzinfo=UTC).timestamp() * 1000)
    assert designation_cleared_by("Questionable", None, FINAL_FRI, None,
                                  sleeper_updated_at(_row(sat))) is None


def test_leftover_designation_still_cleared():
    mon = int(datetime(2026, 11, 9, 17, 0, tzinfo=UTC).timestamp() * 1000)
    assert designation_cleared_by("Questionable", None, FINAL_FRI, None,
                                  sleeper_updated_at(_row(mon))) == "final_report"
    # Friday evening ET (after midnight UTC) is still the final report's day.
    fri_eve = int(datetime(2026, 11, 14, 2, 0, tzinfo=UTC).timestamp() * 1000)
    assert designation_cleared_by("Questionable", None, FINAL_FRI, None,
                                  sleeper_updated_at(_row(fri_eve))) == "final_report"
    assert designation_cleared_by("Questionable", None, FINAL_FRI) == "final_report"


def test_updated_at_parsing():
    assert sleeper_updated_at(None) is None
    assert sleeper_updated_at({"raw": "{}"}) is None
    assert sleeper_updated_at({"raw": {"news_updated": 0}}) is None
