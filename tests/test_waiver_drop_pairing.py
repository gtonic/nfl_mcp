"""`_pair_drop`: handcuffs of an at-risk starter, cross-position comparisons
and drops that are only locked for now."""

from nfl_mcp.waiver_target_tools import _pair_drop

SLOTS = {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1}


def _p(pid, pos, team, pts, value, ros, **kw):
    return {"player_id": pid, "name": pid, "position": pos, "team": team,
            "projected_points": pts, "value": value, "ros_total": ros, **kw}


def _roster(gibbs_status=None, gibbs_practice=None):
    return [
        _p("Burrow", "QB", "CIN", 17, 5000, 80),
        _p("Gibbs", "RB", "DET", 18, 9000, 90, injury_status=gibbs_status,
           practice_pattern=gibbs_practice),
        _p("Walker", "RB", "KC", 20, 6000, 85),
        _p("Swift", "RB", "CHI", 10, 3000, 50),
        _p("Smith", "WR", "PHI", 12, 4000, 45),
        _p("Diggs", "WR", "WSH", 9, 2500, 38),
        _p("Evans", "WR", "SF", 9, 2600, 40),
        _p("Bowers", "TE", "LV", 11, 6000, 55),
        _p("Vaki", "RB", "DET", 5, 300, 14),
        _p("Okonkwo", "TE", "WSH", 7, 200, 25),
    ]


TARGET = _p("Monangai", "RB", "CHI", 10, 900, 30)


def test_handcuff_of_a_questionable_starter_is_kept():
    """Week 14 2026, Friday: Gibbs Q with DNP-DNP -- Vaki is not the drop."""
    drop, _ = _pair_drop(TARGET, _roster("Questionable", "DNP-DNP"), SLOTS, set(), 0)
    assert drop is not None and drop["name"] != "Vaki"
    drop, _ = _pair_drop(TARGET, _roster(), SLOTS, set(), 0)
    assert drop["name"] == "Vaki"  # Gibbs healthy: the backup may go


def test_cross_position_uses_market_value_not_raw_ros():
    """A speculative QB2 (135 ROS) must not cost an RB the lineup uses as
    depth (55 ROS) in a one-QB league."""
    roster = [p for p in _roster() if p["name"] not in ("Vaki", "Okonkwo")]
    next(p for p in roster if p["name"] == "Evans")["ros_total"] = 60
    roster.append(_p("Depth", "RB", "HOU", 9, 1500, 55))
    qb2 = _p("QB2", "QB", "NYJ", 13, 150, 135)
    drop, note = _pair_drop(qb2, roster, SLOTS, set(), 0)
    assert drop is None and "Nobody" in note
    # Same position: ROS still decides.
    rb = _p("RB4", "RB", "NYJ", 10, 100, 70)
    drop, _ = _pair_drop(rb, roster, SLOTS, set(), 0)
    assert drop is not None and drop["name"] == "Depth"


def test_a_locked_drop_is_named_with_when():
    """The add exists, the drop is only locked until his game ends: say so
    rather than "nobody is worth less"."""
    roster = [p for p in _roster() if p["name"] != "Okonkwo"]
    drop, note = _pair_drop(TARGET, roster, SLOTS, set(), 0, locked_ids={"Vaki"})
    assert drop is None and "once his game is over" in note and "Vaki" in note


def _w(pid, pos, team, weekly, **kw):
    return {"player_id": pid, "name": pid, "position": pos, "team": team,
            "projected_points": weekly[15], "value": None, "ros_total": sum(weekly.values()),
            "ros_weekly": weekly, **kw}


def test_cross_position_without_market_value_uses_the_lineup():
    """No market value on either side: a QB2 behind a starter adds nothing to
    the lineup, the RB in the FLEX does -- raw ROS (QB2 51 > RB 27) used to
    pair them."""
    slots = {"QB": 1, "RB": 1, "FLEX": 1}
    roster = [_w("QB1", "QB", "A", {15: 20, 16: 20, 17: 20}),
              _w("RB1", "RB", "B", {15: 15, 16: 15, 17: 15}),
              _w("RB2", "RB", "C", {15: 9, 16: 9, 17: 9}),
              _w("WR9", "WR", "D", {15: 1, 16: 1, 17: 1})]
    qb2 = _w("QB2", "QB", "E", {15: 17, 16: 17, 17: 17})
    drop, note = _pair_drop(qb2, roster, slots, set(), 0)
    assert drop is None and "Nobody" in note
    # A receiver who would start in the FLEX over the WR9 is a real gain.
    wr = _w("WR5", "WR", "F", {15: 12, 16: 12, 17: 12})
    drop, _ = _pair_drop(wr, roster, slots, set(), 0)
    assert drop is not None and drop["name"] in ("WR9", "RB2")
