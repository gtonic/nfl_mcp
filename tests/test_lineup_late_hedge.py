"""`_price_late_hedge`: a swap that benches an at-risk late starter for an
earlier player is measured against keeping him with the late-swap option."""

from nfl_mcp.lineup_optimizer_tools import PlayerAnalysis, _price_late_hedge


def _a(name, pos, kick, pts, **kw):
    return PlayerAnalysis(player_name=name, player_id=name, position=pos, team="X",
                          opponent="Y", kickoff=kick, projected_points=pts, **kw)


SUN_1300 = "2026-12-13T18:00:00Z"
SUN_1625 = "2026-12-13T21:25:00Z"
MON = "2026-12-15T01:15:00Z"


def _swap(gain=3.0):
    return {"action": "swap", "bench_in": "Vaki", "bench_in_points": 12.1,
            "bench_out": "Evans", "bench_out_points": 9.1, "slot": "FLEX",
            "out_slot": "FLEX", "moves": [], "gain": gain,
            "reason": "Vaki projects 3.0 more points"}


def _evans():
    return _a("Evans", "WR", SUN_1625, 9.1, injury_status="Questionable",
              practice_status="LP", practice_pattern="DNP-DNP-LP")


def test_week_14_evans_keeps_the_hedge():
    """Sunday 18:00, week 14 2026: Evans (Q, 16:25 ET) in FLEX, Vaki (13:00 ET)
    and Warren (Monday) on the bench."""
    seats = [("FLEX", _evans())]
    bench = [_a("Vaki", "RB", SUN_1300, 12.1), _a("Warren", "RB", MON, 9.7)]
    change = _swap()
    _price_late_hedge(change, seats, bench)
    hedge = change["late_swap_hedge"]
    assert hedge["fallback"] == "Warren"
    assert change["gain"] < 2.0  # below MEANINGFUL_SWAP_GAIN: marginal now
    assert "late-swap option" in change["reason"]


def test_no_fallback_still_counts_the_option_as_zero():
    seats = [("FLEX", _evans())]
    bench = [_a("Vaki", "RB", SUN_1300, 12.1)]
    change = _swap()
    _price_late_hedge(change, seats, bench)
    # Without a fallback, keeping him is worth less than his if-active points.
    assert change.get("late_swap_hedge", {}).get("fallback") is None


def test_healthy_or_confirmed_starter_untouched():
    for out, newcomer_kick in (
        (_a("Evans", "WR", SUN_1625, 9.1), SUN_1300),  # healthy
        (_a("Evans", "WR", SUN_1625, 9.1, injury_status="Questionable",
            gameday_status="active"), SUN_1300),  # list is out
    ):
        change = _swap()
        _price_late_hedge(change, [("FLEX", out)],
                          [_a("Vaki", "RB", newcomer_kick, 12.1), _a("Warren", "RB", MON, 9.7)])
        assert change["gain"] == 3.0 and "late_swap_hedge" not in change


def test_a_newcomer_who_kicks_off_later_is_the_fallback():
    """Burrow (Q, Saturday) for Ward (Sunday), week 16 2026."""
    burrow = _a("Burrow", "QB", "2026-12-26T21:30:00Z", 16.3, injury_status="Questionable",
                practice_status="LP", practice_pattern="LP")
    ward = _a("Ward", "QB", "2026-12-27T21:05:00Z", 17.0)
    change = {"action": "swap", "bench_in": "Ward", "bench_in_points": 17.0, "bench_out": "Burrow",
              "bench_out_points": 16.3, "slot": "QB", "out_slot": "QB", "moves": [], "gain": 0.7,
              "reason": "Ward projects 0.7 more points"}
    _price_late_hedge(change, [("QB", burrow)], [ward])
    assert change["late_swap_hedge"]["fallback"] == "Ward"
    assert change["late_swap_hedge"]["newcomer_can_wait"] is True
    assert change["gain"] < 0
