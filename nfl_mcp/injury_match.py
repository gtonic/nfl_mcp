"""Join injury reports to Sleeper players across the two id spaces.

`player_injuries` and `injury_history` carry ESPN
athlete ids; `athletes` and every roster carry Sleeper ids. The two are
unrelated numbers — Jayden Daniels is 4426348 in one and 11566 in the other —
and 12 of ~2600 report rows collide by accident with a *different* Sleeper
player (ESPN 8439 is Aaron Rodgers, Sleeper 8439 is Demetris Robertson). So a
lookup by id finds nothing for the player asked about and, occasionally, a
stranger's injury. The join has to go through (normalized name, team), using
the same normalization the nflverse lookup uses.
"""

from __future__ import annotations

import json

from .injury_service import worst_status
from .opportunity_tools import norm_name
from .teams import normalize_team


def sleeper_injury_status(row: dict | None) -> str | None:
    """Sleeper's injury status for an athlete row, or None.

    Read from the stored raw payload: the top-level `status` column carries
    roster status ("Active"/"Inactive"), which is a different question.
    """
    if not row:
        return None
    raw = row.get("raw")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    return (raw or {}).get("injury_status") if isinstance(raw, dict) else None


def _espn_id(row: dict | None) -> str | None:
    """The ESPN athlete id Sleeper's payload names for an athlete row, or None."""
    if not row:
        return None
    raw = row.get("raw")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None
    value = (raw or {}).get("espn_id") if isinstance(raw, dict) else None
    return str(value) if value not in (None, "") else None


# Short first names the two feeds use for the same player (ESPN "Robert",
# Sleeper "Bobby"). The only first-name fallback find_report accepts: a generic
# prefix rule matched "Chris Smith" to "Christian Smith" and "Jay" to "Jaylon".
# "Stephen" and "Steven" are different names, not spellings of one. Used for
# matching only, never displayed.
_FIRST_NAME_ALIASES = {
    "zach": "zachary", "zack": "zachary", "zak": "zachary",
    "rob": "robert", "bob": "robert", "bobby": "robert", "robbie": "robert",
    "will": "william", "bill": "william", "billy": "william", "willie": "william",
    "josh": "joshua", "mike": "michael", "chris": "christopher", "matt": "matthew",
    "nick": "nicholas", "dan": "daniel", "danny": "daniel", "jon": "jonathan",
    "johnny": "jonathan", "ben": "benjamin", "alex": "alexander", "cam": "cameron",
    "ken": "kenneth", "kenny": "kenneth", "sam": "samuel", "sammy": "samuel",
    "tony": "anthony", "joe": "joseph", "joey": "joseph", "jake": "jacob",
    "dave": "david", "jim": "james", "jimmy": "james", "tom": "thomas",
    "tommy": "thomas", "tim": "timothy", "andy": "andrew", "drew": "andrew",
    "ed": "edward", "eddie": "edward", "rich": "richard", "rick": "richard",
    "ricky": "richard", "greg": "gregory", "pat": "patrick", "steve": "steven",
    "jeff": "jeffrey", "nate": "nathaniel", "fred": "frederick",
    "doug": "douglas", "gabe": "gabriel",
}


def _alias_key(name: str) -> str:
    """``norm_name`` output with the first name mapped onto its canonical form."""
    first, _, rest = name.partition(" ")
    return f"{_FIRST_NAME_ALIASES.get(first, first)} {rest}".strip()


class _TeamNames:
    """``team -> {normalized athlete names}`` from a database, read on demand.

    Only the alias fallback asks, so most indexes never touch the database.
    ``db=None`` uses the shared database.
    """

    def __init__(self, db):
        self._db = db
        self._cache: dict[str, set[str]] = {}

    def __call__(self, team: str) -> set[str]:
        if team not in self._cache:
            names: set[str] = set()
            try:
                db = self._db
                if db is None:
                    from .database import get_shared_db
                    db = get_shared_db()
                for row in db.get_athletes_by_team(team) or []:
                    if isinstance(row, dict) and (n := norm_name(row.get("full_name"))):
                        names.add(n)
            except Exception:
                names = set()
            self._cache[team] = names
        return self._cache[team]


def team_names_from(db) -> _TeamNames:
    """A ``team_names`` lookup for ``build_injury_index`` over ``db``."""
    return _TeamNames(db)


class _InjuryIndex(dict):
    """``{(normalized name, team): report}`` plus the fallback lookups.

    A plain dict to every caller; ``find_report`` also consults ``by_id``
    (ESPN id -> report) and ``aliases`` (canonical first name + team).
    ``team_names`` (team -> normalized athlete names), when set, lets the
    alias fallback see that a teammate owns the report's exact name.
    """

    def __init__(self):
        super().__init__()
        self.aliases: dict[tuple[str, str], list[dict]] = {}
        self.by_id: dict[str, dict] = {}
        self.team_names = None


def build_injury_index(injuries: list[dict], team_names=None) -> dict[tuple[str, str], dict]:
    """Index the stored (ESPN) injury reports by (normalized name, team).

    ``team_names``: optional ``team -> set of normalized athlete names``
    callable (see ``_InjuryIndex``).
    """
    index = _InjuryIndex()
    index.team_names = team_names or _TeamNames(None)
    for row in injuries:
        name = norm_name(row.get("player_name"))
        team = normalize_team(row.get("team_id")) or ""
        if row.get("player_id"):
            index.by_id[str(row["player_id"])] = row
        if name:
            index[(name, team)] = row
            index.aliases.setdefault((_alias_key(name), team), []).append(row)
    return index


def _same_position(athlete_row: dict | None, report: dict) -> bool:
    mine = ((athlete_row or {}).get("position") or "").upper()
    theirs = (report.get("position") or "").upper()
    return not (mine and theirs and mine != theirs)


def find_report(
    athlete_row: dict | None, injury_index: dict[tuple[str, str], dict], team: str | None
) -> dict | None:
    """The injury report row for a Sleeper athlete, or None.

    The ESPN id Sleeper names for the athlete first (an exact join). Then the
    exact normalized name on the team. Then, on the same team and only when
    exactly one report qualifies: the same canonical first name via a known
    nickname ("Bobby" = "Robert", "Zach" = "Zachary") -- refused when the
    positions contradict, when the report carries a different ESPN id than
    the athlete's, or when a teammate owns the report's exact name (brothers).
    Never a guess between two teammates, and no bare prefix rule: "Chris" is
    not "Christian", "Jay" is not "Jaylon".
    """
    name = norm_name((athlete_row or {}).get("full_name"))
    if not name:
        return None
    team_key = normalize_team(team) or ""
    espn_id = _espn_id(athlete_row)
    if espn_id and isinstance(injury_index, _InjuryIndex):
        by_id = injury_index.by_id.get(espn_id)
        if by_id is not None and (not team_key
                                  or (normalize_team(by_id.get("team_id")) or "") == team_key):
            return by_id
    hit = injury_index.get((name, team_key))
    if hit is not None or not isinstance(injury_index, _InjuryIndex) or not team_key:
        return hit
    rows = [r for r in injury_index.aliases.get((_alias_key(name), team_key), [])
            if _same_position(athlete_row, r)
            and not (espn_id and r.get("player_id") and str(r["player_id"]) != espn_id)
            and not _owned_by_teammate(injury_index, r, team_key)]
    return rows[0] if len(rows) == 1 else None


def _owned_by_teammate(index: _InjuryIndex, report: dict, team: str) -> bool:
    """Whether another athlete on ``team`` has the report's exact name."""
    lookup = index.team_names
    if lookup is None:
        return False
    try:
        names = lookup(team) or ()
    except Exception:
        return False
    return norm_name(report.get("player_name")) in names


def report_ids_for(athlete_rows: list[dict], injury_index: dict[tuple[str, str], dict]) -> list[str]:
    """ESPN report ids for Sleeper athletes — the ids `injury_history` is keyed by."""
    ids = []
    for row in athlete_rows:
        report = find_report(row, injury_index, row.get("team_id"))
        if report and report.get("player_id"):
            ids.append(str(report["player_id"]))
    return ids


def reserve_lifted(sleeper_status: str | None, report: dict | None,
                   news_flags: list[dict] | None = None) -> bool:
    """Whether a reserve-list status from Sleeper (IR / PUP / NFI) is stale:
    the team activated him, per the report's own text or the fresh news
    (`news_signals.reserve_lifted`). Sleeper lagged a day on A.J. Brown
    (2026-10-17: activated Saturday, questionable for Sunday, still "IR" on
    Sleeper) and he projected 0 and was suggested for the IR slot."""
    from . import news_signals
    from .ros import is_reserve
    if not is_reserve(sleeper_status):
        return False
    return (news_signals.activation_in((report or {}).get("injury_description"))
            or news_signals.reserve_lifted(news_flags))


def _after_final_report(final_report: dict | None, news_flags: list[dict] | None) -> bool:
    """Whether the news reports a game designation (``designated``) on a
    later US Eastern day than the team's final report: added after it
    (Saturday). Sleeper's own ``news_updated`` is not enough -- it moves for
    any note about the player, and a leftover Questionable stayed."""
    day = (final_report or {}).get("date")
    if not day:
        return False
    from . import news_signals
    from .practice_reports import to_eastern
    for f in news_flags or []:
        if f.get("flag") != "designated" or f.get("conditional"):
            continue
        when = news_signals._parse_date(f.get("date_reported"))
        if when is not None and to_eastern(when).date().isoformat() > str(day)[:10]:
            return True
    return False


def carry_window(injury_index, team: str | None) -> dict | None:
    """The team's status window (`status_carryover.windows`) an index from
    `status_carryover.injury_index` carries, or None."""
    carried = getattr(injury_index, "carried", None) or {}
    return carried.get(normalize_team(team) or team)


def designation_cleared_by(sleeper_status: str | None, report_status: str | None,
                           final_report: dict | None = None,
                           news_flags: list[dict] | None = None,
                           window: dict | None = None) -> str | None:
    """Why a Sleeper game designation (Questionable / Doubtful) is stale, or
    None: ``"final_report"`` when the team's final practice report is out and
    gives him none (`practice_reports.final_designation`; every designation
    is on it), ``"news"`` when fresh news says so ("not on the final injury
    report", `news_signals.designation_cleared`). Never while the ESPN report
    still carries a designation of its own. Michael Wilson, week 9 2026: Q on
    Sleeper from Monday, off the Cardinals' final report Friday, still priced
    as questionable on Saturday.

    ``"returned_in_game"``: inside the team's status window (``window``: the
    last game has kicked off, no practice report of the next one yet) the
    designation is the one Sleeper set while he was questionable to return,
    and the news says he came back in that game with nothing since
    (`news_signals.returned_in_game`). Woody Marks, week 16 2026: ankle
    before halftime, back for the second half and 17 carries, "Questionable"
    on Sleeper and discounted by a fifth for week 17 four days later."""
    from . import news_signals
    from .projections import availability
    if report_status or availability(sleeper_status) not in ("questionable", "doubtful"):
        return None
    if final_report and final_report.get("date") and not final_report.get("game_status") \
            and not _after_final_report(final_report, news_flags):
        # A designation Sleeper set after the final report is a later
        # addition, not a leftover: Pat Freiermuth, week 10 2026, added
        # Saturday (illness, Q) for the Sunday-night game, was "cleared" by
        # Friday's report and dropped from the late-game risk.
        return "final_report"
    if news_signals.designation_cleared(news_flags):
        return "news"
    if window and not window.get("ahead") and news_signals.returned_in_game(
            news_flags, window.get("last_kickoff")):
        return "returned_in_game"
    return None


def resolve_injury(
    athlete_row: dict | None, injury_index: dict[tuple[str, str], dict], team: str,
    news_flags: list[dict] | None = None, final_report: dict | None = None,
) -> dict | None:
    """Combine Sleeper's status with the ESPN injury report, worst case wins.

    Returns ``{status, source, sleeper_status, report_status, injury_type}``
    or None when neither source says anything. Disagreement is the
    normal state around kickoff, not an anomaly: on 2026-09-20 ESPN had Brock
    Bowers at doubtful while Sleeper still said questionable, and taking the
    milder reading put a 0.9 multiplier on a player who did not play.

    The exception: a reserve-list status from Sleeper that the team has
    lifted (`reserve_lifted`: "the Patriots activated Brown from injured
    reserve Saturday"; `news_flags` are the player's news signals) -- then
    the report's game designation (Questionable, ...) is his status, and
    ``reserve_lifted: True`` says so. Likewise a Questionable / Doubtful
    from Sleeper that the team's final report (``final_report``) or fresh
    news no longer carries, or that was an in-game "questionable to return"
    he returned from (`designation_cleared_by`): he is healthy, and the
    result is None.

    An index from `status_carryover.injury_index` also says which teams'
    statuses still describe a game already played; for those an Out /
    Doubtful is read for the next game (``carried_over`` in the result,
    ``sleeper_status`` stays what Sleeper sends).
    """
    from .ros import is_reserve  # deferred: ros is heavy
    raw_sleeper_status = sleeper_status = sleeper_injury_status(athlete_row)
    report = find_report(athlete_row, injury_index, team)
    report_status = (report or {}).get("injury_status")
    # A designation for a game already played is not a verdict on the next
    # one (`status_carryover`); the index built there carries the window.
    window = (getattr(injury_index, "carried", None) or {}).get(normalize_team(team) or team)
    if window:
        from .status_carryover import sleeper_forward
        sleeper_status = sleeper_forward(sleeper_status, report is not None, window)
    # "Active" is the report's way of saying "no injury", so it must not beat a
    # real designation from the other source.
    if report_status == "Active":
        report_status = None
    lifted = reserve_lifted(sleeper_status, report, news_flags)
    if lifted:
        status = None if is_reserve(report_status) else report_status
        report_status = status
    elif designation_cleared_by(
            sleeper_status, report_status, final_report, news_flags,
            # Only his own Questionable / Doubtful: an Out carried over as an
            # open question was not an in-game "questionable to return".
            window if sleeper_status == raw_sleeper_status else None):
        status = None
    else:
        status = worst_status(sleeper_status, report_status)
    if not status:
        return None
    # Carried over: the feeds, read as before, would have said something worse.
    as_sent = worst_status(raw_sleeper_status,
                           (report or {}).get("carried_from") or report_status)
    carried = bool(window) and not lifted and status != as_sent
    return {
        "status": status,
        "source": ("report" if lifted
                   else "both" if sleeper_status and report_status
                   else "report" if report_status else "sleeper"),
        "sleeper_status": raw_sleeper_status,
        "report_status": report_status,
        "injury_type": (report or {}).get("injury_type"),
        **({"reserve_lifted": True} if lifted else {}),
        # Read for the next game: the feeds still carry last game's status.
        **({"carried_over": {
            "from": as_sent,
            "last_kickoff": (window or {}).get("last_kickoff"),
            "note": ("status is about an earlier game than the week asked about"
                     if (window or {}).get("ahead") else
                     "status was set for a game already played; priced as an open "
                     "question until the next practice report"),
        }} if carried else {}),
    }


# How old a stored report may be before a tool that was handed no status stops
# trusting it. Reports are cleared when a crawl no longer lists them, so a row
# is current as of the last crawl; this only guards against a prefetch that
# has not run for days.
LOOKUP_MAX_AGE_HOURS = 72


def lookup_injury(db, player_name: str | None, team: str | None,
                  windows: dict[str, dict] | None = None) -> dict | None:
    """Current injury for a player known only by name and team, or None.

    For tools whose callers pass players as plain dicts: without this they
    project anyone they were not explicitly told about at full health, while
    the briefing — reading the same database — benches him. ``windows``:
    `status_carryover.windows` for the week asked about, so a status set for
    another game is read the way the briefing reads it.
    """
    team = normalize_team(team)
    if not db or not player_name or not team:
        return None
    report_index: dict[tuple[str, str], dict] = {}
    if hasattr(db, "find_player_injury"):
        report = db.find_player_injury(player_name, team, max_age_hours=LOOKUP_MAX_AGE_HOURS)
        if isinstance(report, dict):
            from .status_carryover import forward_reports
            report_index = build_injury_index(forward_reports([report], windows))
    if windows:
        report_index = report_index or build_injury_index([])
        report_index.carried = windows  # type: ignore[attr-defined]
    athlete = {"full_name": player_name}
    if hasattr(db, "search_athletes_by_name"):
        wanted = norm_name(player_name)
        for row in db.search_athletes_by_name(player_name, limit=10) or []:
            if (isinstance(row, dict) and norm_name(row.get("full_name")) == wanted
                    and normalize_team(row.get("team_id")) == team):
                athlete = row
                break
    return resolve_injury(athlete, report_index, team, status_news(db, athlete, team),
                          final_report_for(db, athlete, team))


def final_report_for(db, athlete_row: dict | None, team: str | None,
                     season: int | None = None, week: int | None = None) -> dict | None:
    """His line on the team's final practice report when Sleeper gives him a
    game designation (`practice_reports.final_designation`); None otherwise
    (nothing to look up)."""
    from .projections import availability
    if db is None or not athlete_row or availability(sleeper_injury_status(athlete_row)) not in (
            "questionable", "doubtful"):
        return None
    from .practice_reports import final_designation
    name = athlete_row.get("full_name") or athlete_row.get("name")
    return final_designation(db, name, normalize_team(team or athlete_row.get("team_id")),
                             season=season, week=week)


def status_news(db, athlete_row: dict | None, team: str | None) -> list[dict] | None:
    """The player's news flags when Sleeper's status may be stale: a reserve
    list (`reserve_news`) or a game designation the news may since have
    lifted (`designation_cleared_by`); None otherwise."""
    from .projections import availability
    flags = reserve_news(db, athlete_row, team)
    if flags is not None or db is None or not athlete_row:
        return flags
    if availability(sleeper_injury_status(athlete_row)) not in ("questionable", "doubtful"):
        return None
    from . import news_signals
    name = athlete_row.get("full_name") or athlete_row.get("name")
    team = normalize_team(team or athlete_row.get("team_id"))
    return news_signals.player_news(db, name, team) if name else None


def reserve_news(db, athlete_row: dict | None, team: str | None) -> list[dict] | None:
    """The player's news flags when Sleeper lists him on a reserve list --
    Sleeper lags an activation by a day and the news may already say so
    (`reserve_lifted`); None otherwise (nothing to look up)."""
    from .ros import is_reserve
    if db is None or not athlete_row or not is_reserve(sleeper_injury_status(athlete_row)):
        return None
    from . import news_signals
    name = athlete_row.get("full_name") or athlete_row.get("name")
    team = normalize_team(team or athlete_row.get("team_id"))
    return news_signals.player_news(db, name, team) if name else None


def injury_for_row(row: dict, injury_index: dict[tuple[str, str], dict],
                   db=None) -> dict | None:
    """`resolve_injury` for an athlete row, using the row's own team; with a
    `db`, a reserve-list or designated player's news and final practice
    report are read too (`status_news`, `final_report_for`)."""
    team = normalize_team(row.get("team_id")) or ""
    return resolve_injury(row, injury_index, team, status_news(db, row, team),
                          final_report_for(db, row, team))


# A status whose one-week multiplier is at or below this all but rules the
# player out of the week (`misses_this_week`): Out and Doubtful, never
# Questionable. An availability threshold, deliberately not the Doubtful
# multiplier itself: recalibrating what a doubtful week is worth
# (`injury_status.DOUBTFUL_MULT`) must not change who counts as unavailable.
MISSES_WEEK_MAX_MULT = 0.35


def misses_this_week(status: str | None) -> bool:
    """Whether a status all but rules the player out of this week's game.

    Doubtful counts: it rarely plays (1 of 60 relevant doubtful players in
    2023-25). A one-week projection of such a player says nothing about his
    value beyond this week, so tools that act on that projection for longer —
    a drop, a trade — must not.
    """
    from .projections import _injury_mult  # deferred: projections is heavy
    return bool(status) and _injury_mult(status) <= MISSES_WEEK_MAX_MULT
