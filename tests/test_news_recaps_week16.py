"""Week 16 2026: notes that recap a played game or look back on an absence.

On the Tuesday of week 16 four of the ten availability flags in the index
were about a game already played -- "as lead back Jahmyr Gibbs was ruled out
for Week 14" priced Gibbs at P(plays) 0 for a game he was healthy for -- and
Stefon Diggs, who had not practised, was "expected to play" on the strength
of "two more opportunities this week to ... put himself on track to play".
"""
from datetime import UTC, datetime, timedelta

import pytest

from nfl_mcp import news_signals

LIONS = {"gibbs": "jahmyr gibbs", "jahmyr gibbs": "jahmyr gibbs", "vaki": "sione vaki",
         "sione vaki": "sione vaki", "pacheco": "isiah pacheco", "isiah pacheco": "isiah pacheco"}


def _hits(text, owner="owner", names=None, owner_last=""):
    return news_signals.classify(text, owner, names, owner_last)


def _flags(text, owner="owner", names=None, owner_last=""):
    return {h["flag"]: h for h in _hits(text, owner, names, owner_last)}


class TestRecaps:
    @pytest.mark.parametrize("text", [
        "After sustaining the third documented concussion of his career during a Week 14 win "
        "over the Steelers, Lawrence was ruled out in advance of this past Sunday's 16-10 win "
        "over the Texans.",
        "With Darren Waller (knee) inactive, the Panthers used fewer three-tight end sets, which "
        "allowed Tremayne and John Metchie to see more action on offense.",
        "With Darius Cooper (knee) inactive, Moore played a season-high 60 percent of the "
        "offensive snaps against Seattle and recorded his eighth and ninth catches.",
        "Mims (foot) was inactive for Sunday's 20-17 loss to the Bills.",
        "Hutchinson was cleared to play through a hip injury during the Texans' 16-10 loss to "
        "the Jaguars on Sunday, when he caught four of six targets.",
        "Smith was ruled out last week with the same injury.",
    ])
    def test_a_played_game_is_not_this_weeks_availability(self, text):
        assert not set(_flags(text)) & news_signals.AVAILABILITY_FLAGS, text

    @pytest.mark.parametrize("text, flag", [
        ("With Waller (knee) inactive, Tremayne is in line for a bigger role Sunday.", "ruled_out"),
        ("Mims (foot) is listed as inactive for Sunday's game against the Bills.", "ruled_out"),
        ("Smith is on track to play Sunday after sitting out last week's game.",
         "expected_to_play"),
        ("He seems on track to play and Jayden Daniels should provide a more reliable passing "
         "floor than he had last week.", "expected_to_play"),
        ("Johnson (shoulder) has been ruled out for Sunday's game against the Colts.",
         "ruled_out"),
    ])
    def test_the_game_ahead_still_counts(self, text, flag):
        assert flag in _flags(text), text


class TestNamedWeek:
    NOW = datetime(2026, 12, 23, 18, tzinfo=UTC)   # Wednesday of week 16
    GIBBS = ("The 27-year-old ended up handling a heavier workload than expected, as lead back "
             "Jahmyr Gibbs was ruled out for Week 14 due to an ankle injury, while top backup "
             "Sione Vaki missed most of the second half after sustaining a concussion.")

    def _row(self, text, name, team="DET", days=1.0):
        return {"player_name": name, "team_id": team, "injury_description": text,
                "date_reported": (self.NOW - timedelta(days=days)).isoformat()}

    def _index(self, week, *rows):
        return news_signals.build_index(list(rows), self.NOW, week=week)

    def test_the_phrase_carries_its_week(self):
        hits = {h["flag"]: h for h in _hits(self.GIBBS, "isiah pacheco", LIONS, "pacheco")}
        assert hits["ruled_out"]["about"] == "jahmyr gibbs" and hits["ruled_out"]["week"] == 14
        # the title "lead back Jahmyr Gibbs" is not that week's
        assert hits["lead_role"]["about"] == "jahmyr gibbs" and "week" not in hits["lead_role"]

    def test_another_weeks_ruling_is_history(self):
        rows = [self._row(self.GIBBS, "Isiah Pacheco"), self._row("", "Jahmyr Gibbs"),
                self._row("", "Sione Vaki")]
        in_16 = {f["flag"] for f in news_signals.signals_for(self._index(16, *rows),
                                                              "Jahmyr Gibbs", "DET")}
        assert "ruled_out" not in in_16 and "lead_role" in in_16
        in_14 = {f["flag"] for f in news_signals.signals_for(self._index(14, *rows),
                                                              "Jahmyr Gibbs", "DET")}
        assert "ruled_out" in in_14
        # no schedule, no reading: as before
        unknown = {f["flag"] for f in news_signals.signals_for(self._index(None, *rows),
                                                                "Jahmyr Gibbs", "DET")}
        assert "ruled_out" in unknown

    def test_this_weeks_ruling_counts_before_the_rollover(self):
        # Monday of week 15's last game: "ruled out for the Week 16 game".
        row = self._row("Head coach Kellen Moore said Monday that Shough (shoulder) has been "
                        "ruled out for the Saints' Week 16 game against the Cardinals.",
                        "Tyler Shough", "NO", days=2.0)
        assert datetime.fromisoformat(row["date_reported"]) < news_signals.week_start(self.NOW)
        flags = news_signals.signals_for(self._index(16, row), "Tyler Shough", "NO")
        assert [f["flag"] for f in flags] == ["ruled_out"]
        assert news_signals.signals_for(self._index(None, row), "Tyler Shough", "NO") == []

    def test_next_weeks_return_is_not_this_weeks(self):
        row = self._row("Washington is expected to play in Week 17 against the Colts.",
                        "Parker Washington", "JAX")
        assert news_signals.signals_for(self._index(16, row), "Parker Washington", "JAX") == []
        assert news_signals.signals_for(self._index(17, row), "Parker Washington", "JAX")

    def test_a_start_is_one_games(self):
        row = self._row("Tom Pelissero reports Patrick Mahomes (hamstring) is expected to start "
                        "in Week 15 against the Patriots.", "Patrick Mahomes", "KC", days=4.0)
        assert news_signals.signals_for(self._index(16, row), "Patrick Mahomes", "KC") == []
        assert [f["flag"] for f in news_signals.signals_for(
            self._index(15, row), "Patrick Mahomes", "KC")] == ["lead_role"]

    def test_a_role_two_games_back_is_dropped_last_weeks_is_kept(self):
        old = self._row("The Lions got by with a committee of Vaki and Pacheco in the team's "
                        "Week 14 win over the Titans while Gibbs was sidelined.", "Sione Vaki")
        rows = [old, self._row("", "Isiah Pacheco"), self._row("", "Jahmyr Gibbs")]
        for name in ("Sione Vaki", "Isiah Pacheco", "Jahmyr Gibbs"):
            assert news_signals.signals_for(self._index(16, *rows), name, "DET") == [], name
        # in week 15 it is last week's game: Vaki's and Pacheco's, not Gibbs'
        index = self._index(15, *rows)
        assert [f["flag"] for f in news_signals.signals_for(index, "Sione Vaki", "DET")] == [
            "committee"]
        assert [f["flag"] for f in news_signals.signals_for(index, "Isiah Pacheco", "DET")] == [
            "committee"]
        assert news_signals.signals_for(index, "Jahmyr Gibbs", "DET") == []

    def test_current_week_reads_the_schedule(self):
        class Db:
            def get_schedule_week_spans(self):
                return [{"season": 2026, "week": 15, "last_kickoff": "2026-12-22T01:15:00Z"},
                        {"season": 2026, "week": 16, "last_kickoff": "2026-12-29T01:15:00Z"}]
        assert news_signals.current_week(Db(), TestNamedWeek.NOW) == 16
        assert news_signals.current_week(object()) is None


class TestConditionsAndHopes:
    def test_should_inversion_is_a_condition(self):
        hits = _hits("Should Brown not be able to suit up versus Indianapolis, Samaje Perine "
                     "could take over lead-back duties.", "chase brown",
                     {"brown": "chase brown", "perine": "samaje perine"}, "brown")
        assert hits and all(h.get("conditional") for h in hits), hits

    @pytest.mark.parametrize("text", [
        "He'll have two more opportunities this week to potentially log some reps and put "
        "himself on track to play Saturday in Minnesota.",
        "McVay said the Rams are hoping Adams will be ready to play Friday against the Seahawks.",
        "Vrabel said Saturday that the Patriots are hopeful that the quarterback will be ready "
        "to play.",
    ])
    def test_a_hope_is_not_an_expectation(self, text):
        assert "expected_to_play" not in _flags(text), text

    def test_hope_and_expectation_is_one(self):
        assert "expected_to_play" in _flags(
            "The hope and expectation is that he'll be ready to play Week 15 in Houston.")


class TestAbsenceBehindHim:
    @pytest.mark.parametrize("text", [
        "Though Bowers -- who returned to action in Week 14 after missing two games -- was "
        "limited at practice this week, Kubiak said that Bowers is in line to play more snaps.",
        "That's unlikely to impact his availability after he returned from a multi-week absence "
        "and made it through the past two games.",
        "Jacobs suited up for a second consecutive game after a three-week absence due to "
        "finger surgery.",
        "Williams is back after missing two games due to a minor procedure.",
        "The tight end returned this season from a season-ending ACL injury he suffered in "
        "Week 9 of last season.",
    ])
    def test_no_absence(self, text):
        assert not {"multi_week_absence", "week_to_week"} & set(_flags(text)), text

    @pytest.mark.parametrize("text", [
        "Smith will be eligible to return after missing four games.",
        "Kmet is out after his season-ending Achilles surgery.",
        "Jones is expected to miss at least three weeks.",
    ])
    def test_an_absence_ahead_still_counts(self, text):
        assert "multi_week_absence" in _flags(text), text


class TestAttribution:
    def test_a_committee_of_two_is_theirs(self):
        hits = _hits("Gibbs appears to be on track to return to a lead role out of the Detroit "
                     "backfield, after the Lions got by with a committee of Vaki and Pacheco in "
                     "the team's Week 14 win over the Titans while Gibbs was sidelined.",
                     "sione vaki", LIONS, "vaki")
        committee = {h["about"] for h in hits if h["flag"] == "committee"}
        assert committee == {"sione vaki", "isiah pacheco"}
        assert {h["about"] for h in hits if h["flag"] == "lead_role"} == {"jahmyr gibbs"}

    def test_splitting_with_a_teammate_stays_the_owners(self):
        flags = _flags("Swift is a low-end RB2 as he splits the backfield with Kyle Monangai.",
                       "dandre swift", {"swift": "dandre swift", "monangai": "kyle monangai"},
                       "swift")
        assert flags["committee"]["about"] == "dandre swift"

    def test_having_the_hot_hand_is_not_a_committee(self):
        assert "committee" not in _flags(
            "With Taylor having the hot hand, McGowan seems unlikely to have enough of a role.")
        assert "committee" in _flags("The Lions may go with the hot hand at running back.")
        assert "committee" in _flags("The team may end up going with a hot-hand approach.")

    def test_a_title_with_in_names_the_back(self):
        names = {"walker": "kenneth walker", "kenneth walker": "kenneth walker",
                 "kelce": "travis kelce"}
        flags = _flags("The Chiefs leaned heavily on their workhorse running back in Kenneth "
                       "Walker, with Mahomes targeting Travis Kelce eight times.",
                       "patrick mahomes", names, "mahomes")
        assert flags["lead_role"]["about"] == "kenneth walker"
        warren = _flags("Jaylen Warren has functioned as Pittsburgh's lead back in Dowdle's "
                        "absence.", "jaylen warren",
                        {"warren": "jaylen warren", "dowdle": "rico dowdle"}, "warren")
        assert warren["lead_role"]["about"] == "jaylen warren"

    def test_managed_practice_reps_are_not_a_snap_count(self):
        assert "limited_snaps" not in _flags(
            "His limited participation is likely procedural as the Raiders manage his reps in "
            "order for him to play on game day.")
        assert "limited_snaps" in _flags("The Raiders will manage his snaps on Sunday.")

    def test_not_among_those_placed_on_injured_reserve(self):
        assert _hits("As Auman notes, Irving wasn't included among the group of players that the "
                     "Buccaneers placed on injured reserve Wednesday.", "bucky irving",
                     {"irving": "bucky irving"}, "irving") == []

    def test_games_already_sat_out(self):
        assert _hits("Evans is still rehabbing his right Achilles tendon despite sitting out four "
                     "games earlier this year.", "mike evans") == []
