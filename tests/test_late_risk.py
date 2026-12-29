"""Late-game risk planner: when a questionable starter has to be decided.

Synthetic week (2026 week 6 shape): TNF Thu 00:15 UTC, Sunday early 17:00,
late 20:25, SNF Mon 00:20, MNF Tue 00:15 (02:15 Vienna). "Now" is Friday.
"""
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nfl_mcp import late_risk as lr

NOW = datetime(2026, 10, 16, 20, 0, tzinfo=UTC)          # Fri 22:00 Vienna
TNF = datetime(2026, 10, 23, 0, 15, tzinfo=UTC)          # next Thu night (for the TNF case)
EARLY = datetime(2026, 10, 18, 17, 0, tzinfo=UTC)        # Sun 19:00 Vienna
LATE = datetime(2026, 10, 18, 20, 25, tzinfo=UTC)        # Sun 22:25
SNF = datetime(2026, 10, 19, 0, 20, tzinfo=UTC)          # Mon 02:20
MNF = datetime(2026, 10, 20, 0, 15, tzinfo=UTC)          # Tue 02:15


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def player(name, pos, kick, pts, slot=None, status=None, practice=None, pattern=None,
           locked=False, pid=None, **extra):
    row = {"name": name, "player_id": pid or name.lower().replace(" ", "_"), "position": pos,
           "team": "XX", "projected_points": pts, "kickoff": iso(kick) if kick else None,
           "locked": locked, "injury_status": status, "practice_status": practice,
           "practice_pattern": pattern, "news_flags": [], "gameday_status": None, **extra}
    if slot:
        row["slot"] = slot
    return row


def evans(**kw):
    base = {"status": "Questionable", "practice": "DNP", "pattern": "DNP-DNP"}
    base.update(kw)
    return player("Mike Evans", "WR", MNF, 7.9, slot="WR", **base)


def flex(name="Romeo Doubs", kick=EARLY, pts=7.1):
    return player(name, "WR", kick, pts, slot="FLEX")


class TestPlayProbability:
    @pytest.mark.parametrize("status,practice,pattern,expected", [
        ("Questionable", "DNP", "DNP-DNP", 0.56),
        ("Questionable", "DNP", "DNP", 0.72),
        ("Questionable", "LP", "DNP-LP", 0.66),
        ("Questionable", "FP", "LP-FP", 0.86),
        ("Questionable", None, None, 0.68),
        ("Doubtful", None, None, 0.02),
        ("Out", None, None, 0.0),
        (None, None, None, 1.0),
    ])
    def test_designation_and_practice(self, status, practice, pattern, expected):
        p, _ = lr.play_probability({"injury_status": status, "practice_status": practice,
                                    "practice_pattern": pattern})
        assert p == expected

    def test_published_gameday_list_settles_it(self):
        assert lr.play_probability({"injury_status": "Questionable",
                                    "gameday_status": "inactive"})[0] == 0.0
        assert lr.play_probability({"injury_status": "Questionable",
                                    "gameday_status": "active"})[0] == 1.0

    def test_news_caps_and_floors(self):
        p, basis = lr.play_probability({"injury_status": "Questionable", "practice_status": "FP",
                                        "news_flags": [{"flag": "unlikely_to_play"}]})
        assert p == 0.25 and "unlikely to play" in basis
        p, _ = lr.play_probability({"injury_status": "Questionable", "practice_status": "DNP",
                                    "practice_pattern": "DNP-DNP",
                                    "news_flags": [{"flag": "expected_to_play"}]})
        assert p == 0.85


class TestRiskReasons:
    def test_healthy_and_limited_is_no_risk(self):
        assert lr.risk_reasons({"injury_status": None, "practice_status": "LP"}) == []
        assert lr.risk_reasons({"injury_status": None}) == []

    def test_dnp_without_designation_news_and_tags(self):
        assert lr.risk_reasons({"injury_status": None, "practice_status": "DNP"})
        assert lr.risk_reasons({"injury_status": None,
                                "news_flags": [{"flag": "game_time_decision"}]})
        assert "designation Questionable" in lr.risk_reasons({"injury_status": "Questionable"})

    def test_confirmed_active_is_settled(self):
        assert lr.risk_reasons({"injury_status": "Questionable", "gameday_status": "active"}) == []

    def test_if_active_points_lifts_the_discount(self):
        # DNP-DNP: 0.54 before inactives, 0.82 once confirmed active.
        assert lr.if_active_points({"projected_points": 7.9, "injury_status": "Questionable",
                                    "practice_status": "DNP", "practice_pattern": "DNP-DNP"}) == 12.0
        assert lr.if_active_points({"projected_points": 0.0, "injury_status": "Out"}) is None


class TestMondayNightStarter:
    """Evans: MNF, every replacement plays Sunday -> decide before Sunday."""

    def test_better_sunday_replacement_means_swap_before_its_kickoff(self):
        starters = [evans(), flex()]
        bench = [player("Bench WR", "WR", EARLY, 10.5), player("Late WR", "WR", LATE, 9.0)]
        out = lr.plan_contingencies(starters, bench, now=NOW)
        plan = out["at_risk"][0]
        assert plan["recommendation"] == "swap_now"
        assert plan["options"]["swap"]["player"] == "Bench WR"
        assert plan["decision_deadline"] == iso(EARLY)
        assert plan["decision_deadline_local"].startswith("2026-10-18T19:00")
        assert plan["inactives_expected_local"].startswith("2026-10-20T00:45")
        assert plan["options"]["wait"] is None
        assert all(not r["unlocked_at_his_inactives"] for r in plan["replacements"])
        assert "after every replacement has locked" in plan["summary"]
        assert out["earliest_deadline"] == iso(EARLY)

    def test_close_call_keeps_him_but_names_the_deadline(self):
        out = lr.plan_contingencies([evans(), flex()], [player("Bench WR", "WR", LATE, 8.4)], now=NOW)
        plan = out["at_risk"][0]
        assert plan["recommendation"] == "keep"
        assert plan.get("close_call") is True
        assert plan["decision_deadline"] == iso(LATE)
        assert "before his inactives" in plan["summary"]

    def test_best_band_deadline_is_the_earliest_lock(self):
        bench = [player("Late WR", "WR", LATE, 10.0), player("Early WR", "WR", EARLY, 9.6)]
        plan = lr.plan_contingencies([evans(), flex()], bench, now=NOW)["at_risk"][0]
        assert plan["options"]["swap"]["player"] == "Late WR"
        # Early WR is within BEST_BAND of the best and locks first.
        assert plan["decision_deadline"] == iso(EARLY)

    def test_same_game_bench_player_is_a_fallback(self):
        bench = [player("Same Game WR", "WR", MNF, 6.0), player("Sunday WR", "WR", EARLY, 7.0)]
        plan = lr.plan_contingencies([evans(), flex()], bench, now=NOW)["at_risk"][0]
        assert plan["recommendation"] == "wait"
        assert plan["options"]["wait"]["fallback"] == "Same Game WR"
        assert plan["options"]["wait"]["check_at_local"].startswith("2026-10-20T00:50")
        # 7.9 + (1 - 7.9 / 12.0) * 6.0
        assert plan["options"]["wait"]["expected_points"] == pytest.approx(9.95, abs=0.1)


class TestRearrange:
    """Ropeway, week 6: Evans (WR slot, MNF, Q) and DeVonta Smith (FLEX,
    Sunday). The only player unlocked at Evans' inactives is Rachaad White,
    a free-agent back in the same Monday game -- he cannot take a WR slot."""

    def lineup(self):
        return [evans(), player("DeVonta Smith", "WR", EARLY, 9.0, slot="FLEX")]

    def test_swap_with_the_flex_receiver_keeps_the_monday_back(self):
        fa = [player("Rachaad White", "RB", MNF, 6.0)]
        bench = [player("Sunday WR", "WR", EARLY, 5.0)]
        plan = lr.plan_contingencies(self.lineup(), bench, fa, open_spots=1, now=NOW)["at_risk"][0]
        assert plan["recommendation"] == "wait"
        wait = plan["options"]["wait"]
        assert wait["fallback"] == "Rachaad White" and wait["requires_rearrange"] is True
        # 7.9 + (1 - 7.9 / 12.0) * 6.0
        assert wait["expected_points"] == pytest.approx(9.95, abs=0.1)
        step = plan["rearrange"]
        assert step["with"] == "DeVonta Smith" and step["unlocks_fallback"] == "Rachaad White"
        assert [(m["player"], m["to_slot"]) for m in step["moves"]] == [
            ("Mike Evans", "FLEX"), ("DeVonta Smith", "WR")]
        # Smith's Sunday kickoff locks the swap: the first deadline.
        assert step["act_by"] == iso(EARLY)
        assert plan["decision_deadline"] == iso(EARLY)
        assert plan["summary"].startswith("move Mike Evans to FLEX and DeVonta Smith to WR before Sun")
        assert "Rachaad White" in plan["summary"]

    def test_already_in_flex_needs_no_rearrange(self):
        """The briefing's seating (Evans in FLEX) finds White directly."""
        fa = [player("Rachaad White", "RB", MNF, 6.0)]
        starters = [player("Mike Evans", "WR", MNF, 7.9, slot="FLEX", status="Questionable",
                           practice="DNP", pattern="DNP-DNP"),
                    player("DeVonta Smith", "WR", EARLY, 9.0, slot="WR")]
        plan = lr.plan_contingencies(starters, [], fa, open_spots=1, now=NOW)["at_risk"][0]
        assert plan["recommendation"] == "wait"
        assert "rearrange" not in plan and "requires_rearrange" not in plan["options"]["wait"]
        assert plan["decision_deadline"] == iso(MNF)

    def test_no_rearrange_once_the_flex_starter_is_locked(self):
        fa = [player("Rachaad White", "RB", MNF, 6.0)]
        later = EARLY + timedelta(minutes=10)
        starters = [evans(), player("DeVonta Smith", "WR", EARLY, 9.0, slot="FLEX", locked=True)]
        plan = lr.plan_contingencies(starters, [], fa, open_spots=1, now=later)["at_risk"][0]
        assert plan["options"]["wait"] is None and "rearrange" not in plan

    def test_a_same_slot_fallback_is_not_displaced_by_a_weaker_rearrange(self):
        fa = [player("Rachaad White", "RB", MNF, 4.0)]
        bench = [player("Monday WR", "WR", MNF, 6.0)]
        plan = lr.plan_contingencies(self.lineup(), bench, fa, open_spots=1, now=NOW)["at_risk"][0]
        assert plan["options"]["wait"]["fallback"] == "Monday WR"
        assert "rearrange" not in plan

    def test_rearrange_needs_eligible_slots(self):
        # A TE in the TE slot cannot trade seats with a WR in WR.
        starters = [evans(), player("Some TE", "TE", EARLY, 6.0, slot="TE")]
        fa = [player("Rachaad White", "RB", MNF, 6.0)]
        plan = lr.plan_contingencies(starters, [], fa, open_spots=1, now=NOW)["at_risk"][0]
        assert plan["options"]["wait"] is None and "rearrange" not in plan


class TestSundayStarters:
    def test_early_starter_with_a_late_bench_option_waits(self):
        s = player("Zay Flowers", "WR", EARLY, 9.0, slot="WR", status="Questionable",
                   practice="LP", pattern="LP")
        bench = [player("Ladd McConkey", "WR", LATE, 5.7)]
        plan = lr.plan_contingencies([s], bench, now=NOW)["at_risk"][0]
        assert plan["recommendation"] == "wait"
        assert plan["options"]["wait"]["check_at_local"].startswith("2026-10-18T17:35")
        assert plan["decision_deadline"] == iso(LATE)
        assert "17:30" in plan["summary"]

    def test_snf_starter_only_same_game_players_are_fallbacks(self):
        s = player("SNF WR", "WR", SNF, 10.0, slot="WR", status="Questionable", practice="LP")
        bench = [player("Early WR", "WR", EARLY, 8.0), player("Late WR", "WR", LATE, 7.0),
                 player("Monday WR", "WR", MNF, 4.0)]
        plan = lr.plan_contingencies([s], bench, now=NOW)["at_risk"][0]
        fallbacks = [r["player"] for r in plan["replacements"] if r["unlocked_at_his_inactives"]]
        assert fallbacks == ["Monday WR"]
        assert plan["recommendation"] == "wait"  # 10 + 0.24 * 4 beats 8.0

    def test_tnf_starter_is_decided_at_his_own_inactives(self):
        now = datetime(2026, 10, 22, 12, 0, tzinfo=UTC)
        sunday = TNF + timedelta(days=3)
        s = player("TNF RB", "RB", TNF, 12.0, slot="RB", status="Questionable", practice="DNP",
                   pattern="DNP-DNP")
        plan = lr.plan_contingencies([s], [player("Sunday RB", "RB", sunday, 9.0)], now=now)["at_risk"][0]
        assert plan["recommendation"] == "wait"
        assert plan["options"]["wait"]["check_at"] == iso(TNF - timedelta(minutes=85))


class TestEdges:
    def test_officially_inactive_swaps_to_any_unlocked_option(self):
        s = evans(gameday_status="inactive")
        out = lr.plan_contingencies([s, flex()], [player("Monday WR", "WR", MNF, 3.0)],
                                    now=MNF - timedelta(minutes=60))
        plan = out["at_risk"][0]
        assert plan["recommendation"] == "swap_now"
        assert plan["play_probability"] == 0.0

    def test_locked_starter_and_locked_replacements_are_skipped(self):
        out = lr.plan_contingencies([evans(locked=True)], [player("B", "WR", EARLY, 9)], now=NOW)
        assert out["at_risk"] == []
        later = EARLY + timedelta(minutes=10)
        plan = lr.plan_contingencies([evans()], [player("Locked WR", "WR", EARLY, 20.0, locked=True)],
                                     now=later)["at_risk"][0]
        assert plan["recommendation"] == "no_alternative"

    def test_healthy_lineup_has_nothing_to_plan(self):
        out = lr.plan_contingencies([player("A", "WR", EARLY, 10, slot="WR")], [], now=NOW)
        assert out["at_risk"] == [] and "No starter" in out["summary"]

    def test_slot_eligibility_and_flex_chain(self):
        # Evans in WR; the bench has only an RB: the FLEX WR moves into the WR
        # slot and the RB takes the FLEX.
        bench = [player("Bench RB", "RB", EARLY, 11.0), player("Bench QB", "QB", EARLY, 20.0)]
        plan = lr.plan_contingencies([evans(), flex()], bench, now=NOW)["at_risk"][0]
        assert [r["player"] for r in plan["replacements"]] == ["Bench RB"]
        row = plan["replacements"][0]
        assert row["via"] == "Romeo Doubs"
        assert [m["to_slot"] for m in row["moves"]] == ["WR", "FLEX", "BENCH"]

    def test_free_agent_on_a_full_roster_names_the_drop(self):
        bench = [player("Keeper", "WR", EARLY, 6.0, value=4000),
                 player("Hurt WR1", "WR", EARLY, 0.5, status="Questionable", value=6000),
                 player("Cut Me", "TE", LATE, 3.0, value=200)]
        fa = [player("FA WR", "WR", LATE, 11.0)]
        plan = lr.plan_contingencies([evans(), flex()], bench, fa, open_spots=0, now=NOW)["at_risk"][0]
        row = next(r for r in plan["replacements"] if r["player"] == "FA WR")
        assert row["source"] == "free_agent" and row["drop"] == "Cut Me"
        assert "drop_note" in plan

    def test_a_bench_option_beats_an_add_within_add_cost(self):
        bench = [player("Bench WR", "WR", EARLY, 9.0), player("Cut Me", "TE", LATE, 1.0)]
        fa = [player("FA WR", "WR", EARLY, 9.3)]
        plan = lr.plan_contingencies([evans(), flex()], bench, fa, open_spots=0, now=NOW)["at_risk"][0]
        assert plan["options"]["swap"]["player"] == "Bench WR"

    def test_no_droppable_player_means_no_free_agent(self):
        fa = [player("FA WR", "WR", LATE, 11.0)]
        plan = lr.plan_contingencies([evans()], [], fa, open_spots=0, now=NOW)["at_risk"][0]
        assert plan["replacements"] == []

    def test_open_roster_spots(self):
        league = {"roster_positions": ["QB", "WR", "BN", "BN", "IR"]}
        assert lr.open_roster_spots(league, {"players": ["1", "2", "3"], "reserve": ["3"]}) == 2
        assert lr.open_roster_spots(league, {"players": ["1", "2", "3", "4"]}) == 0

    def test_needed_positions_cover_flex(self):
        assert lr.needed_positions([player("A", "RB", EARLY, 5, slot="FLEX", status="Doubtful")]) \
            == ["RB", "TE", "WR"]
        assert lr.needed_positions([player("A", "RB", EARLY, 5, slot="RB")]) == []


class TestWaiverClaims:
    """Monday of week 16 2026, planning the week-17 final around Mike Evans
    (Q): the fallback was Keenan Allen, same game, on waivers until
    Wednesday's run. The planner moves bench players and instant adds only,
    so the plan named no free agent at all -- and, once it listed claims, did
    not say what one was worth against keeping, swapping or waiting."""
    WED_RUN = datetime(2026, 10, 14, 7, 0, tzinfo=UTC)

    def _claim(self, name="Keenan Allen", pts=8.4, kick=MNF, lands=None, pos="WR"):
        lands = lands or self.WED_RUN
        return player(name, pos, kick, pts, claim={
            "processes_at": lands.isoformat(), "processes_at_local": "2026-10-14T09:00:00+02:00",
            "reason": "locked on waivers since last week's game kicked off, until the waiver-day run"})

    def _plan(self, fa, bench=None, now=None, **kw):
        bench = [player("Bench WR", "WR", LATE, 6.0)] if bench is None else bench
        return lr.plan_contingencies([evans(), flex()], bench, fa, now=now or NOW - timedelta(days=4),
                                     **kw)["at_risk"][0]

    def test_a_claim_that_lands_in_time_is_weighed_as_the_fallback(self):
        plan = self._plan([self._claim()], open_spots=0)
        assert [c["player"] for c in plan["waiver_claims"]] == ["Keenan Allen"]
        row = plan["waiver_claims"][0]
        assert row["claim_processes_at"] == "2026-10-14T07:00:00Z" and row["needs_drop"] is True
        assert row["on_waivers_because"].startswith("locked on waivers")
        # Same game as Evans: still movable when his inactives are out, so he
        # is what "wait" would fall back on. Evans: 7.9 expected, 12.0 if
        # active, so he sits in 34% of the weeks: 7.9 + 0.34 * 8.4.
        assert row["unlocked_at_his_inactives"] is True and row["role"] == "fallback"
        assert row["expected_points"] == lr.wait_points(7.9, 12.0, 0.56, 8.4) == 10.8
        assert row["gain"] == 2.9 and row["drop"] == "Bench WR"
        # Not a replacement the planner moves: keep / swap / wait are as without him.
        assert all(r["player"] != "Keenan Allen" for r in plan["replacements"])
        without = self._plan([], open_spots=0)
        assert without["options"]["claim"] is None and "claim" not in without
        assert {k: v for k, v in plan["options"].items() if k != "claim"} \
            == {k: v for k, v in without["options"].items() if k != "claim"}
        assert plan["recommendation"] == without["recommendation"] == "keep"
        assert "ahead of you in the waiver order" in plan["waiver_claims_note"]

    def test_a_claim_worth_making_is_the_first_step(self):
        plan = self._plan([self._claim()], open_spots=0)
        without = self._plan([], open_spots=0)
        assert plan["options"]["claim"] == {
            "player": "Keenan Allen", "player_id": "keenan_allen", "role": "fallback",
            "expected_points": 10.8, "gain": 2.9, "enter_by": "2026-10-14T07:00:00Z",
            "enter_by_local": "2026-10-14T09:00:00+02:00", "drop": "Bench WR", "drop_id": "bench_wr"}
        # It can lose: the recommendation stays what to do without it.
        assert plan["claim"]["otherwise"] == "keep"
        assert plan["claim"]["summary"] == (
            "claim Keenan Allen (8.4) before Wed 14.10. 09:00, dropping Bench WR: if it goes "
            "through, he is the fallback at Mike Evans' inactives (~Tue 20.10. 00:45; he locks "
            "Tue 20.10. 02:15) -- 10.8 expected vs 7.9 without")
        assert plan["summary"] == f"{plan['claim']['summary']}; if it does not: {without['summary']}"
        # Entering the claim is the first deadline.
        assert without["decision_deadline"] == iso(LATE)
        assert plan["decision_deadline"] == "2026-10-14T07:00:00Z"

    def test_the_gain_is_over_the_recommendation_without_the_claim(self):
        # A later bench player makes "wait" the recommendation (7.9 + 0.34 * 6.0 = 9.9):
        # the claim is worth what he adds as the better fallback.
        bench = [player("Late WR", "WR", MNF, 6.0)]
        plan = self._plan([self._claim()], bench=bench)
        assert plan["recommendation"] == "wait" and plan["options"]["wait"]["expected_points"] == 9.9
        assert plan["waiver_claims"][0]["gain"] == 0.9 and plan["claim"]["otherwise"] == "wait"
        assert "10.8 expected vs 9.9 without; if it does not: wait for" in plan["summary"]
        # Below the bar he is named, and the plan stays the plan.
        small = self._plan([self._claim("Barely", 6.9)], bench=bench)
        assert small["waiver_claims"][0]["gain"] == 0.4 < lr.CLAIM_MARGIN
        assert small["options"]["claim"] is None and "claim" not in small
        assert small["summary"].startswith("wait for") and small["summary"].endswith(
            "; on waivers: Barely (6.9) -- a claim processes Wed 14.10. 09:00, before Mike Evans' kickoff")
        assert small["decision_deadline"] == iso(MNF) and plan["decision_deadline"] == iso(self.WED_RUN)
        # An instant add that is the plan is what the claim has to beat.
        swap = self._plan([player("FA WR", "WR", LATE, 11.0), self._claim("Claim WR", 12.0)],
                          open_spots=1)
        assert swap["recommendation"] == "swap_now" and swap["waiver_claims"][0]["gain"] == 1.0

    def test_a_claim_that_locks_before_his_inactives_has_to_start_outright(self):
        early = self._plan([self._claim("Early", 9.0, kick=EARLY)])
        row = early["waiver_claims"][0]
        assert row["unlocked_at_his_inactives"] is False and row["role"] == "starter"
        assert row["expected_points"] == 9.0 and row["gain"] == 1.1
        assert "if it goes through, start him over Mike Evans -- 9.0 expected vs 7.9 without" \
            in early["summary"]
        # Within the swap margin of keeping him: listed, no step.
        close = self._plan([self._claim("Early", 6.5, kick=EARLY)])
        assert "gain" not in close["waiver_claims"][0] and close["options"]["claim"] is None
        # Better than the starter even if he plays: started outright, not a fallback.
        star = self._plan([self._claim("Star", 13.0)])["waiver_claims"][0]
        assert star["role"] == "starter" and star["expected_points"] == 13.0

    def test_only_claims_that_help_and_fit_the_slot(self):
        fa = [self._claim("Worse", 5.0), self._claim("A Back", 12.0, pos="RB"),
              self._claim("Better", 9.0), self._claim("Best", 9.5),
              self._claim("Early Worse", 5.5, kick=EARLY)]
        # No fallback on the bench: any claim still unlocked at his inactives is one.
        plan = self._plan(fa)
        assert [c["player"] for c in plan["waiver_claims"]] == ["Best", "Better", "Worse"]
        assert plan["options"]["claim"]["player"] == "Best"
        # With one, a claim has to beat it; a claim that locks first has to beat every option.
        plan = self._plan(fa, bench=[player("Late WR", "WR", MNF, 6.0)])
        assert [c["player"] for c in plan["waiver_claims"]] == ["Best", "Better"]

    def test_a_claim_nobody_can_be_dropped_for_is_no_step(self):
        plan = self._plan([self._claim("Solo", 5.0)], bench=[], open_spots=0)
        row = plan["waiver_claims"][0]
        assert row["drop"] is None and "gain" not in row
        assert plan["options"]["claim"] is None and "claim" not in plan
        assert plan["summary"].endswith("but the bench has nobody to drop for him")

    def test_two_starters_do_not_count_on_the_same_claim(self):
        olave = player("Chris Olave", "WR", MNF, 8.0, slot="FLEX", status="Questionable",
                       practice="DNP", pattern="DNP-DNP")
        plans = lr.plan_contingencies(
            [evans(), olave], [player("Bench WR", "WR", LATE, 6.0)],
            [self._claim(), self._claim("Second", 8.0)], now=NOW - timedelta(days=4))["at_risk"]
        assert {p["player"]: p["claim"]["player"] for p in plans} \
            == {"Mike Evans": "Keenan Allen", "Chris Olave": "Second"}

    def test_a_published_inactive_is_past_claiming(self):
        out = evans(gameday_status="inactive")
        plan = lr.plan_contingencies([out, flex()], [player("Late WR", "WR", MNF, 6.0)],
                                     [self._claim()], now=NOW - timedelta(days=4))["at_risk"][0]
        assert "waiver_claims" not in plan and plan["options"]["claim"] is None

    def test_a_claim_landing_after_his_kickoff_is_no_use(self):
        plan = self._plan([self._claim(lands=MNF + timedelta(hours=7))])
        assert "waiver_claims" not in plan and "on waivers" not in plan["summary"]
        assert plan["options"]["claim"] is None

    def test_instant_free_agents_stay_in_the_options(self):
        plan = self._plan([player("FA WR", "WR", LATE, 11.0), self._claim("Claim WR", 12.0)],
                          open_spots=1)
        assert plan["options"]["swap"]["player"] == "FA WR"
        assert [c["player"] for c in plan["waiver_claims"]] == ["Claim WR"]


class TestBuildBlock:
    async def test_free_agents_timeout_degrades_to_bench(self, monkeypatch):
        async def slow(*_a, **_k):
            import asyncio
            await asyncio.sleep(1)
            return []
        monkeypatch.setattr(lr, "free_agent_options", slow)
        out = await lr.build_block([evans()], [player("B", "WR", LATE, 9.5)],
                                   league={"roster_positions": ["WR", "BN"]}, rosters=[],
                                   mine={"players": ["a"]}, db=MagicMock(), season=2026, week=6,
                                   now=NOW, budget=0.05)
        assert out["free_agents_checked"] is False
        assert "bench players only" in out["free_agents_note"]
        assert out["at_risk"][0]["recommendation"] == "swap_now"

    async def test_no_risk_reads_no_free_agents(self, monkeypatch):
        fa = AsyncMock(return_value=[])
        monkeypatch.setattr(lr, "free_agent_options", fa)
        out = await lr.build_block([player("A", "WR", EARLY, 10, slot="WR")], [],
                                   league={}, rosters=[], mine={}, db=None, season=2026, week=6, now=NOW)
        fa.assert_not_called()
        assert out["at_risk"] == []


class TestFreeAgentOptions:
    async def test_instant_adds_only_projected_in_league_scoring(self):
        db = MagicMock()
        db.get_week_opponents = MagicMock(return_value={"SF": "WSH", "LV": "BUF", "WSH": "SF",
                                                         "BUF": "LV"})
        db.get_athletes_by_positions = MagicMock(return_value=[
            {"id": "1", "full_name": "Free One", "position": "WR", "team_id": "LV", "status": "Active",
             "raw": {"depth_chart_order": 1}},
            {"id": "2", "full_name": "Taken Two", "position": "WR", "team_id": "SF", "status": "Active",
             "raw": {"depth_chart_order": 1}},
        ])
        db.get_all_current_injuries = MagicMock(return_value=[])
        db.get_week_game_states = MagicMock(return_value={
            "LV": {"kickoff": iso(LATE)}, "SF": {"kickoff": iso(MNF)}})
        projections = {"projections": [{"player": "Free One", "team": "LV", "position": "WR",
                                        "projected_points": 7.6}]}
        with patch("nfl_mcp.projections.project_players", AsyncMock(return_value=projections)) as proj, \
             patch("nfl_mcp.sleeper_tools.get_transactions", AsyncMock(return_value={"transactions": []})):
            out = await lr.free_agent_options({"league_id": "L", "settings": {}}, [{"players": ["2"]}],
                                              db, 2026, 6, ["WR"], now=NOW)
        assert [r["name"] for r in out] == ["Free One"]
        assert out[0]["kickoff"] == iso(LATE) and out[0]["projected_points"] == 7.6
        assert [i["name"] for i in proj.call_args.args[0]] == ["Free One"]


    async def test_a_player_locked_on_waivers_comes_with_his_claim(self):
        """Monday: last week's game locks him until Wednesday's run, days
        before his next kickoff. He used to be left out as "not instant"."""
        monday = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)
        next_sunday = EARLY + timedelta(days=7)
        db = MagicMock()
        db.get_week_opponents = MagicMock(return_value={"LV": "BUF", "BUF": "LV"})
        db.get_athletes_by_positions = MagicMock(return_value=[
            {"id": "1", "full_name": "Locked One", "position": "WR", "team_id": "LV",
             "status": "Active", "raw": {"depth_chart_order": 1}}])
        db.get_all_current_injuries = MagicMock(return_value=[])
        db.get_week_game_states = MagicMock(side_effect=lambda season, week: {
            "LV": {"kickoff": iso(next_sunday if week == 7 else EARLY)}})
        projections = {"projections": [{"player": "Locked One", "team": "LV", "position": "WR",
                                        "projected_points": 8.4}]}
        league = {"league_id": "L", "settings": {"waiver_day_of_week": 2, "waiver_clear_days": 2}}
        with patch("nfl_mcp.projections.project_players", AsyncMock(return_value=projections)), \
             patch("nfl_mcp.sleeper_tools.get_transactions", AsyncMock(return_value={"transactions": []})):
            out = await lr.free_agent_options(league, [], db, 2026, 7, ["WR"], now=monday)
        assert [r["name"] for r in out] == ["Locked One"]
        assert out[0]["claim"]["processes_at"] == "2026-10-21T07:00:00+00:00"
        assert "locked on waivers" in out[0]["claim"]["reason"]


class TestWiring:
    async def test_briefing_block_uses_the_recommended_lineup(self, monkeypatch):
        from nfl_mcp import briefing_tools
        monkeypatch.setattr(lr, "_now", lambda: NOW)
        monkeypatch.setattr(lr, "free_agent_options", AsyncMock(return_value=[]))
        games = {"SF": {"kickoff": iso(MNF)}, "BAL": {"kickoff": iso(EARLY)}}
        my_all = [{"name": "Mike Evans", "team": "SF", "position": "WR", "player_id": "2216",
                   "projected_points": 7.9},
                  {"name": "Bench Guy", "team": "BAL", "position": "WR", "player_id": "9",
                   "projected_points": 10.0}]
        proj = {"projections": [
            {"player": "Mike Evans", "team": "SF", "position": "WR", "projected_points": 7.9,
             "injury_status": "Questionable", "practice_status": "DNP", "practice_pattern": "DNP-DNP"},
            {"player": "Bench Guy", "team": "BAL", "position": "WR", "projected_points": 10.0}]}
        out = await briefing_tools._late_game_risk(
            [{"slot": "WR", "player": "Mike Evans"}], my_all, proj,
            [{"name": "Mike Evans", "team": "SF", "player_id": "2216"}], games,
            league={"roster_positions": ["WR", "BN"]}, rosters=[], mine={"players": ["2216", "9"]},
            db=MagicMock(), season=2026, week=6)
        plan = out["at_risk"][0]
        assert plan["player"] == "Mike Evans" and plan["recommendation"] == "swap_now"
        assert plan["decision_deadline_local"].startswith("2026-10-18T19:00")

    def test_from_analysis_shape(self):
        row = lr.from_analysis({"player_name": "A", "player_id": "1", "position": "WR", "team": "SF",
                                "projected_points": 5, "injury_status": "Questionable",
                                "practice_pattern": "DNP", "kickoff": iso(MNF), "locked": False}, "WR")
        assert row["name"] == "A" and row["slot"] == "WR" and row["kickoff"] == iso(MNF)


class TestNewsMovesExpectedPoints:
    """Evans, week 6: Q + DNP-DNP-DNP but "still expected to play" -- the
    projection (practice discount only) and P(plays) (news floor 0.85) must
    not disagree in the keep/swap call."""

    def test_expected_to_play_reprices_keep(self):
        e = evans(news_flags=[{"flag": "expected_to_play"}])
        plan = lr.plan_contingencies([e, flex()], [player("Bench RB", "WR", LATE, 9.5)], now=NOW)["at_risk"][0]
        active = plan["if_active_points"]
        assert plan["play_probability"] == 0.85
        assert plan["expected_points"] == round(0.85 * active, 1)
        assert plan["expected_points"] > 7.9
        assert plan["options"]["keep"]["expected_points"] == plan["expected_points"]
        assert "news moved" in plan["expected_points_basis"]
        assert plan["recommendation"] == "keep"

    def test_unlikely_to_play_lowers_keep(self):
        e = evans(news_flags=[{"flag": "unlikely_to_play"}])
        plan = lr.plan_contingencies([e, flex()], [player("Bench WR", "WR", LATE, 6.0)], now=NOW)["at_risk"][0]
        assert plan["expected_points"] == round(0.25 * plan["if_active_points"], 1)
        assert plan["recommendation"] == "swap_now"

    def test_no_news_keeps_the_projection(self):
        plan = lr.plan_contingencies([evans(), flex()], [player("Bench WR", "WR", LATE, 6.0)], now=NOW)["at_risk"][0]
        assert plan["expected_points"] == 7.9
        assert plan["expected_points_basis"].startswith("projection")

    async def test_build_block_fills_missing_news_flags(self, monkeypatch):
        """`analyze_lineup` rows carry no news flags: the block reads them."""
        from nfl_mcp import news_signals
        monkeypatch.setattr(news_signals, "index_for", lambda db, rows: {"k": []})
        monkeypatch.setattr(news_signals, "signals_for", lambda index, name, team: (
            [{"flag": "expected_to_play", "weight": 1.0}] if name == "Mike Evans" else []))
        db = MagicMock()
        db.get_all_current_injuries = MagicMock(return_value=[])
        out = await lr.build_block([evans(), flex()], [player("Bench WR", "WR", LATE, 9.5)],
                                   league=None, rosters=None, mine=None, db=db, season=2026,
                                   week=6, now=NOW)
        plan = out["at_risk"][0]
        assert plan["play_probability"] == 0.85
        assert "news moved" in plan["expected_points_basis"]
