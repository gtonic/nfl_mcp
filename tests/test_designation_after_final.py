"""A designation the news reports after the team's final report (Saturday)
is not cleared by it: Pat Freiermuth, week 10 2026. Sleeper touching the
player for another reason is not enough."""

from nfl_mcp.injury_match import designation_cleared_by
from nfl_mcp.news_signals import classify

FINAL_FRI = {"date": "2026-11-13", "listed": False, "game_status": None}


def _flag(when, flag="designated"):
    return {"flag": flag, "date_reported": when, "snippet": "x"}


def test_saturday_designation_news_keeps_it():
    flags = [_flag("2026-11-14T18:00:00Z")]
    assert designation_cleared_by("Questionable", None, FINAL_FRI, flags) is None


def test_leftover_designation_still_cleared():
    # Designation news from before / on the final report's day (Friday
    # evening ET is still Friday) does not keep a leftover.
    for when in ("2026-11-10T18:00:00Z", "2026-11-14T02:00:00Z"):
        assert designation_cleared_by("Questionable", None, FINAL_FRI,
                                      [_flag(when)]) == "final_report"
    # Other Saturday news is not a designation.
    assert designation_cleared_by("Questionable", None, FINAL_FRI,
                                  [_flag("2026-11-14T18:00:00Z", "practice_progress")]) \
        == "final_report"
    assert designation_cleared_by("Questionable", None, FINAL_FRI) == "final_report"


def test_designated_flag_phrases():
    def flags(text):
        return [f["flag"] for f in classify(text, owner="Pat Freiermuth")]
    assert "designated" in flags("Freiermuth was added to the Steelers' injury report Saturday "
                                 "with an illness and is listed as questionable for Sunday night.")
    assert "designated" in flags("Freiermuth is questionable to play Sunday.")
    assert "designated" not in flags("Freiermuth is not listed as questionable.")
    assert "designated" not in flags("Freiermuth caught five passes for 60 yards.")
