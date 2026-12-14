"""A rest DNP week (no injury, no designation on the final report) is not a
practice warning: Stefon Diggs, week 14 2026."""

from nfl_mcp.lineup_optimizer_tools import LineupOptimizer, PlayerAnalysis


def _diggs(note: bool):
    return PlayerAnalysis(
        player_name="Stefon Diggs", player_id="1", position="WR", team="WSH", opponent="HOU",
        practice_status="DNP", practice_pattern="DNP-DNP-DNP", practice_trend="steady",
        practice_note="DNP with no injury listed ..." if note else None,
        no_designation_on_final=note, projected_points=9.3)


def _reasoning(a):
    opt = LineupOptimizer(db=None, auto_project=False)
    return opt.calculate_confidence(a)[2]


def test_rest_week_is_not_a_warning():
    r = _reasoning(_diggs(True))
    assert not any("Did not practice" in x for x in r)
    assert any("rest" in x for x in r)


def test_a_real_dnp_still_warns():
    r = _reasoning(_diggs(False))
    assert any("Did not practice" in x for x in r)
