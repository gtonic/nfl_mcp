"""Late-risk findings of week 16 2026: wait pricing, shared replacements, the
drop near the season's end, and the at-risk bench player who plays first."""
from datetime import timedelta

import pytest

from nfl_mcp import late_risk as lr
from nfl_mcp.briefing_tools import _mark_late_decisions
from tests.test_late_risk import EARLY, LATE, MNF, NOW, SNF, evans, iso, player


def q(name, pos, kick, pts, slot=None, **kw):
    return player(name, pos, kick, pts, slot=slot, status="Questionable", practice="LP",
                  pattern="LP", **kw)


@pytest.mark.parametrize("fallback", [5.0, 16.3, 25.0])
def test_waiting_is_never_worth_more_than_the_better_outcome(fallback):
    row = q("Burrow", "QB", EARLY, 16.3)
    active = lr.if_active_points(row)
    value = lr.wait_points(16.3, active, 0.66, fallback)
    assert min(active, fallback) - 0.1 <= value <= max(active, fallback) + 0.1


def test_two_starters_do_not_share_a_replacement():
    starters = [q("A", "WR", EARLY, 6.0, "WR"), q("B", "WR", EARLY, 5.0, "WR")]
    bench = [player("Good", "WR", LATE, 11.0), player("Fair", "WR", LATE, 8.0)]
    plans = lr.plan_contingencies(starters, bench, now=NOW)["at_risk"]
    used = {(p["options"]["swap"] or {}).get("player") for p in plans}
    assert used == {"Good", "Fair"}


class TestDrop:
    BENCH = [player("Name Value", "WR", LATE, 2.0, value=5000),
             player("Useful", "RB", LATE, 9.0, value=100)]

    def _drop(self, **kw):
        fa = [player("FA WR", "WR", LATE, 12.0)]
        plan = lr.plan_contingencies([evans()], self.BENCH, fa,
                                     open_spots=0, now=NOW, **kw)["at_risk"][0]
        return next(r for r in plan["replacements"] if r["player"] == "FA WR")["drop"]

    def test_market_value_midseason(self):
        assert self._drop(weeks_left=8) == "Useful"

    def test_projection_at_the_end(self):
        assert self._drop(weeks_left=2) == "Name Value"

    def test_never_one_better_than_the_add(self):
        assert lr._pick_drop([player("Better", "WR", LATE, 13.0, value=1)], set(), NOW, 12.0) is None


class TestStartFirst:
    def test_at_risk_bench_player_who_plays_first(self):
        out = lr.plan_contingencies([player("Ward", "QB", LATE, 17.0, slot="QB")],
                                    [q("Burrow", "QB", EARLY, 16.3)], now=NOW)
        (row,) = out["start_first"]
        assert (row["start"], row["else_start"]) == ("Burrow", "Ward")
        assert row["gain"] > 2
        assert out["earliest_deadline"] == iso(EARLY)
        assert "start Burrow in QB" in out["summary"]

    @pytest.mark.parametrize("bench", [
        q("Burrow", "QB", MNF, 16.3),                       # Ward locks before his inactives
        q("Burrow", "QB", EARLY, 8.0),                      # worse even when active
        player("Burrow", "QB", EARLY, 16.3),                # not at risk
        q("Burrow", "QB", EARLY, 16.3, gameday_status="inactive"),
        q("Burrow", "RB", EARLY, 16.3),                     # wrong slot
    ])
    def test_otherwise_not(self, bench):
        out = lr.plan_contingencies([player("Ward", "QB", LATE, 17.0, slot="QB")], [bench], now=NOW)
        assert out["start_first"] == []

    def test_now_past_his_kickoff(self):
        out = lr.plan_contingencies([player("Ward", "QB", SNF, 17.0, slot="QB")],
                                    [q("Burrow", "QB", EARLY, 16.3, locked=True)],
                                    now=EARLY + timedelta(minutes=5))
        assert out["start_first"] == []


def test_briefing_marks_the_rows_the_block_overrules():
    recommended = [{"player": "Ward"}, {"player": "Evans"}, {"player": "Fine"}]
    changes = [{"start": "Ward"}]
    _mark_late_decisions(recommended, changes, {
        "at_risk": [{"player": "Evans", "recommendation": "swap_now", "summary": "s"},
                    {"player": "Fine", "recommendation": "keep", "summary": "s"}],
        "start_first": [{"start": "Burrow", "else_start": "Ward", "summary": "t",
                         "decision_deadline_local": "x"}]})
    assert recommended[0]["late_decision"]["start"] == "Burrow"
    assert recommended[1]["late_decision"]["action"] == "swap_now"
    assert "late_decision" not in recommended[2]
    assert changes[0]["late_decision"]["action"] == "start_first"


def test_the_drop_is_who_the_remaining_lineups_miss_least():
    """Evans, week 16: Hall (a back, unused in both weeks) goes, not Diggs."""
    bench = [player("Diggs", "WR", EARLY, 6.9, lineup_loss=1.2),
             player("Hall", "RB", LATE, 9.0, lineup_loss=0.0)]
    fa = [player("Ayomanor", "WR", MNF, 8.0)]
    plan = lr.plan_contingencies([evans()], bench, fa, open_spots=0, now=NOW, weeks_left=2)["at_risk"][0]
    row = next(r for r in plan["replacements"] if r["player"] == "Ayomanor")
    assert row["drop"] == "Hall"
    # Hall locks on Sunday, before Evans' Monday list: the add comes first.
    assert plan["recommendation"] == "wait" and row["add_by"] == iso(LATE)
    assert plan["decision_deadline"] == iso(LATE)
    assert "dropping Hall" in plan["summary"]
