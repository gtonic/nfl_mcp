"""Week 17 2026: a note about Keenan Allen closed with the opponent's injury
news -- "with CB Quinyon Mitchell (quad) ruled out and DT Jalen Carter (neck)
deemed doubtful" -- and, neither being a known teammate, the briefing ruled
Allen out.
"""
import pytest

from nfl_mcp import news_signals

NINERS = {"allen": "keenan allen", "keenan allen": "keenan allen", "evans": "mike evans",
          "mike evans": "mike evans", "samuel": None, "walker": "kenneth walker",
          "kenneth walker": "kenneth walker"}


def _hits(text, names=NINERS, owner="keenan allen", last="allen"):
    return {(h["flag"], h["about"]) for h in news_signals.classify(text, owner, names, last)}


@pytest.mark.parametrize("text", [
    "The Eagles are also banged up, of course, with CB Quinyon Mitchell (quad) ruled out and DT "
    "Jalen Carter (neck) deemed doubtful, not to mention the handful of starters on injured "
    "reserve.",
    "Allen gets a boost with cornerback Quinyon Mitchell ruled out for Sunday.",
    "Allen could see softer coverage with Quinyon Mitchell (quad) ruled out.",
    "With Drew Lock (elbow) placed on injured reserve this week, Allen moves up.",
    "With CB Patrick Surtain II (ankle) already ruled out, Allen has a good matchup.",
])
def test_an_unknown_players_absence_is_not_the_owners(text):
    assert not _hits(text), text


@pytest.mark.parametrize("text, who", [
    ("The 49ers will be without WR Keenan Allen (knee), who was ruled out Friday.", "keenan allen"),
    ("WR Keenan Allen (knee) ruled out for Sunday's game.", "keenan allen"),
    ("Allen (knee) has been ruled out for Sunday's game.", "keenan allen"),
    ("With WR Mike Evans (Achilles) ruled out, Allen moves up.", "mike evans"),
    ("RB Kenneth Walker III (ankle) was ruled out for Sunday.", "kenneth walker"),
    # the source misspelled the owner's name
    ("Alen (knee) was ruled out for Sunday's game.", "keenan allen"),
    # the clause has its own subject again
    ("With CB Quinyon Mitchell (quad) limited, Allen was ruled out for Sunday.", "keenan allen"),
])
def test_the_owner_and_his_teammates_still_count(text, who):
    assert ("ruled_out", who) in _hits(text), text


def test_without_an_owners_name_everything_is_the_owners():
    text = "WR Quinyon Mitchell (quad) ruled out for Sunday's game."
    assert _hits(text, {}, "subject", "") == {("ruled_out", "subject")}


def test_the_briefings_index_keeps_him_healthy():
    row = {"player_name": "Keenan Allen", "team_id": "SF", "date_reported": None,
           "injury_description": "The Eagles are banged up with CB Quinyon Mitchell (quad) "
                                 "ruled out and DT Jalen Carter (neck) deemed doubtful."}
    from datetime import UTC, datetime
    now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    index = news_signals.build_index([{**row, "date_reported": now.isoformat()}], now, week=17)
    assert not news_signals.signals_for(index, "Keenan Allen", "SF")
