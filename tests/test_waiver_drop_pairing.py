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
