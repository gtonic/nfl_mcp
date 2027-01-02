"""News-text signals: what the reports say about a player's role.

The injury table already stores a news blurb for most players
(``player_injuries.injury_description``: the ESPN / Rotowire-style line, one
per player, replaced as news arrives), and coaches' words in it carry role
information the usage numbers show only a week or two later: "didn't get
another carry after his fumble", "the two backs are 'gonna rotate'",
"remains week-to-week", "designated to return to practice", "expected to be
the lead back". This reads them with a small rule-based classifier
(:data:`PATTERNS`, phrase lists, negation-aware) into flags:

    benched                 lost his job / the work: benched, no more touches
                            after a fumble, "watched X dominate touches",
                            snaps that dwindled
    committee               a rotation, a split backfield, a timeshare
    lead_role               the lead back, the starter, the primary option,
                            "dominated the touches"
    limited_snaps           a snap count, eased back in, a managed workload,
                            a limited role
    snap_share_drop         a smaller share than before / behind a teammate:
                            "out-snapped by", "dropped to 20 snaps", a
                            season-low snap share, a reduced / secondary
                            role, "worked as the No. 2"
    week_to_week            an injury measured in weeks, not days, with no
                            length ("miss multiple weeks", "multi-week
                            absence", "miss consecutive games")
    multi_week_absence      an absence with a length or an end: "a six-week
                            recovery", "miss at least three weeks", "eligible
                            to return in Week 8", placed on injured reserve /
                            IR-bound (at least four games), season-ending;
                            the parsed length (``weeks`` / ``return_week`` /
                            ``season_ending``, :func:`absence_length`) sets
                            `ros.expected_absence` where the injury feed has
                            no return date (:func:`absence_weeks`)
    designated_to_return    a reserve-list (IR / PUP / NFI) player whose
                            21-day window opened / who was activated
    practice_progress       back at practice ("resumed practicing",
                            "returned to practice", "was spotted at
                            Friday's practice") -- this week's news
    expected_to_play        will play despite the injury tag, "trending
                            toward playing", avoided a designation, not on
                            the final injury report
    unlikely_to_play        "not expected to play", "trending toward
                            missing / an absence", a reporter's read
                            ("got the sense he will not play", "doesn't
                            sound like he'll play", "I'd be surprised if
                            he plays")
    game_time_decision      a game-time decision, a status settled 90
                            minutes before kickoff
    ruled_out               ruled out / won't play / inactive with an injury
                            / "set to miss Week 5"
    inactive_healthy_scratch  "(coach's decision) inactive", a healthy
                            scratch -- reported only (a backup's routine)
    returned_to_game        left a game hurt and came back in it ("has
                            returned to Thursday's game", "exited ..., but
                            returned") -- reported, and read by
                            :func:`returned_in_game`: Sleeper's in-game
                            "Questionable" is stale after it
    left_game               left a game and did not come back ("ruled out
                            for the remainder", "did not return") --
                            reported; undoes an earlier return

Each flag keeps its source snippet, the report date and a recency weight
(``0.5 ** (age_days / HALF_LIFE_DAYS)``; nothing older than
``MAX_AGE_DAYS``). A blurb is attributed clause by clause to the player it is
about -- the nearest player name before the phrase, among the team's names,
else the blurb's own player -- so "Keenum ... backup role after Johnson said
Tyson Bagent will start" is a lead role for Bagent, not for Keenum, and a
teammate's blurb that names him counts for him too; a role named as a title
("bell-cow running back Jonathan Taylor") is the named player's. A phrase
inside a condition ("if Hall can't go, Allen would be the lead back", "if
he's not cleared to play") is ``conditional``: a conditional lead role
counts at ``CONDITIONAL_WEIGHT`` (the handcuff's path to the job), the other
conditional role and availability flags not at all. Precision / recall on
hand-labelled stored sentences: ``python -m evals.news_classifier_eval``.

Since schema v19 the blurbs are not only the injury table's one line per
player: every item of the news sources (`news_sources`: ESPN's fantasy
player feed, NBC Sports / Rotoworld, CBS) is kept in ``player_news``, and
:func:`build_index` reads all of a player's recent items (``news=``) next to
his injury blurb. The same note from two sources (or the injury blurb, which
is ESPN's copy of the RotoWire note) is read once (:func:`text_key`), and a
flag is counted once per player whatever the number of items saying it
(:func:`signals_for`: the most recent wins), so more sources add coverage,
not weight. Sources are not weighted against each other: the ESPN and CBS
items are RotoWire's, the NBC ones Rotoworld's, both beat-reporter
summaries with no accuracy record yet to tell them apart. Availability flags
(``expected_to_play`` / ``unlikely_to_play`` / ``ruled_out``) are about one
game: only items since the week rolled over (:func:`week_start`, Tuesday)
count, and only the newest of them ("unlikely" Wednesday, "expected to play"
Friday: expected to play); ``practice_progress`` and
``inactive_healthy_scratch`` are this week's too (``GAME_FLAGS``). Each flag carries its ``source``, ``url`` and
``snippet``.

What the flags change (:func:`adjustment`) is deliberately small and only
on our model's share of the blend: Sleeper's projections are Rotowire's,
whose writers also wrote the blurb, so their stat line has already seen the
news; our model only sees volume. ``benched`` / ``committee`` /
``limited_snaps`` take a bounded multiplier and a confidence cut;
``lead_role`` / ``expected_to_play`` add confidence; the rest are reported.
When `role_shift` already found a lost role the model's volume is
reweighted from the break week, so a ``benched`` / ``committee`` flag then
moves confidence only. Not backtested yet, so the weights are kept mild:
the live table keeps the latest blurb per player, but every distinct blurb
is now kept in ``injury_news_history`` (schema v17) and
``evals/backtest/signal_history.py`` measures these effects once a few weeks
are collected.

:func:`player_news` is the entry point for other modules (one player, from
the database); :func:`build_index` / :func:`signals_for` serve a batch.
:func:`role_security` folds the role read, the news and teammate context
into one score for waiver and drop decisions. Pure apart from
:func:`player_news`; no network.
"""
from __future__ import annotations

import itertools
import logging
import re
from datetime import UTC, datetime, timedelta

logger = logging.getLogger(__name__)

# Recency: a blurb's weight halves every HALF_LIFE_DAYS; older than
# MAX_AGE_DAYS it is not read at all (the role it describes has had a game or
# two to show up in the usage numbers by then).
HALF_LIFE_DAYS = 4.0
MAX_AGE_DAYS = 10.0
# An undated blurb counts at this weight.
UNDATED_WEIGHT = 0.5

# Flag -> regexes (case-insensitive). Ordered so a more specific flag wins
# the same span (see `classify`). Measured against the hand-labelled
# sentences in ``tests/fixtures/news_labels.jsonl``
# (``python -m evals.news_classifier_eval``; thresholds in
# ``tests/test_news_classifier_eval.py``).
_DAY = r"(?:sunday|monday|thursday|saturday|friday|tonight|this week|week \d+)"
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                 "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_NUM = r"(?:\d{1,2}|" + "|".join(_NUMBER_WORDS) + r")"
# After "return" / "rejoin": what makes it something other than coming back
# into the game -- practice ("able to return to a limited showing in Friday's
# practice"), the sideline ("rejoin the team on the sideline"), an absence
# ("cleared to return Sunday from a two-game absence").
_NOT_A_GAME_RETURN = (r"(?![^.;,]{0,40}\b(?:practice|sideline|showing|session)\b)"
                      r"(?!\s+(?:[\w']+\s+){0,2}from\b)")
PATTERNS: dict[str, tuple[str, ...]] = {
    # A healthy scratch: inactive by the coach's choice, not an injury.
    # For a backup (the third QB, the fifth receiver) it is every week's
    # routine; reported, never priced (the gameday inactive list,
    # `gameday_inactives`, settles a starter's game).
    "inactive_healthy_scratch": (
        r"\bhealthy scratch\b",
        r"\(coach's decision\)",
    ),
    "ruled_out": (
        r"(?<!prior to being )(?<!before being )\bruled out\b"
        r"(?! for the (?:rest|remainder))(?! of bounds)",
        r"\b(?:won't|will not) play\b",
        rf"\bwill miss (?:{_DAY}|the team's|another|(?:a|his|their) (?:second|third|fourth|fifth|"
        r"sixth|\w+ straight|\w+ consecutive))",
        # "Mims (foot) is listed as inactive": inactive with an injury.
        r"\((?!coach)[^)]{2,40}\)\s+(?:(?:is|was|will be|has been)\s+)?(?:listed as\s+)?inactive\b",
        r"\binactive status has (?:now )?been confirmed\b",
        rf"\bset to miss (?:{_DAY}|another (?:game|contest)|(?:a|his|their) (?:first|second|third|fourth|"
        r"fifth|sixth|\w+ straight|\w+ consecutive|next)(?: straight| consecutive)? ?(?:game|contest)?)",
        r"\bruled inactive\b",
        r"\b(?:was|is|were|will be) among (?:the )?(?:team's |[A-Z]\w+'s )?inactives\b",
    ),
    "unlikely_to_play": (
        r"\b(?:not|isn't|is not|aren't|unlikely) (?:expected |likely |going |set )?to (?:play|suit up)\b",
        r"\b(?:only )?an? (?:outside|slim|small|long-?shot) (?:chance|shot) (?:to|of|at) "
        r"(?:play|suit|go)",
        # "likely to miss a second straight game" -- not "several weeks"
        # (week_to_week's) nor "unlikely to miss".
        r"(?<!un)(?<!not )\blikely to (?:sit out|miss)\b(?!\s+(?:at least\s+|the next\s+)?(?:multiple|"
        r"several|a few|a couple|significant|extended|time|the rest|the remainder|\w+ weeks|weeks|"
        r"\w+ games|consecutive))",
        r"\bmore likely than not (?:to |he will |that he will )?(?:sit out|miss)\b",
        rf"\bwill likely (?:sit out|miss) (?:{_DAY}|the|his|a|another)\b",
        # "trending toward missing / sitting out / a second straight absence /
        # not being available" (a hedge before it -- "could be trending" --
        # is part of the phrase, not a condition: see `_conditional`).
        r"\btrending (?:toward|towards) (?:missing|sitting out|not (?:playing|being (?:available|"
        r"active|able to play|ready))|(?:a|an|another|his)(?: [\w-]+){0,2} (?:absence|missed game))",
        # "expected to miss a second consecutive game Sunday" -- one game, not
        # "expected to miss three weeks" (multi_week_absence).
        rf"(?<!not )(?<!un)\bexpected to (?:miss|sit out) (?:(?:a|another|his) (?:second|third|fourth|"
        rf"fifth|sixth)(?: straight| consecutive)? (?:game|contest)|another (?:game|contest)|{_DAY})",
        # A reporter's read, not a ruling: "it doesn't sound like he'll play",
        # "doesn't look like Smith will suit up" -- not "doesn't look like it
        # will prevent him from playing" (the verb has to follow closely).
        r"\b(?:does(?:n't| not)|did(?:n't| not)) (?:sound|look|seem|appear) (?:like|as if|as though)"
        r"(?: (?!not\b|won't\b|miss)[\w'.-]+){1,3} (?:play|suit up|go|be (?:available|active|ready|"
        r"able to (?:play|go)))\b",
        # "I'd be surprised if he plays" -- not "surprised if he didn't play"
        # (the positive read: no flag).
        r"\b(?:I'd|I would|we'd|we would|he'd|he would|she'd|she would|they'd|they would|would) be "
        r"(?:surprised|shocked|stunned) (?:if|to see)(?: (?!not\b|didn't\b|doesn't\b|wasn't\b|isn't\b|"
        r"won't\b|can't\b|couldn't\b|wouldn't\b)[\w'.-]+){1,3} (?:plays?|played|suits? up|suited up|"
        r"(?:is|was) (?:active|available)|dresses|dressed|gets? the start|got the start)\b",
    ),
    "expected_to_play": (
        r"(?<!before being )(?<!after being )\b(?:expected|set|on track|slated|poised|cleared|"
        r"plans?|good|ready) to (?:play|suit up|go)\b",
        r"\bwill play\b(?!\s+(?:week \d+\s+)?with)",
        r"\bcleared (?:from |out of )?(?:the )?concussion protocol\b",
        r"\bin the clear for\b",
        r"\bbe able to (?:play|suit up|go)\b",
        rf"\b(?:likely|should|will) be ready (?:to go\b|for (?:{_DAY}|the|his|this))",
        r"\bexpect (?:him|[a-z'\-]+) to (?:play|suit up)\b",
        r"\bbetter than (?:50/50|a coin flip) to (?:play|suit up)\b",
        r"\bon track to avoid an? (?:injury )?designation\b",
        # "doesn't have a designation for Sunday's contest": the final report
        # left him off (`designation_cleared` reads these).
        r"\b(?:doesn't|does not|didn't|did not|won't|will not) (?:have|carry|receive|get) an? "
        r"(?:injury |game )?designation\b",
        rf"\b(?:poised|set|expected|on track|slated) to return (?:to action|to the lineup|{_DAY})",
        r"\btrending (?:toward|towards) (?:playing|suiting up|being (?:ready|available|active|able to "
        r"(?:play|go|suit up)|cleared)|a return (?:to the lineup|to action|this|for))",
        r"\btrending in the right direction to (?:play|suit up)\b",
        r"(?<!to )(?<!could )\bwithout an? (?:injury )?designation\b",
        r"\b(?:avoided|faded|dodged|shed|escaped|in time to avoid) (?:an? |any )?(?:injury )?"
        r"(?:designation|tag)\b",
        r"\b(?:has|had|carries|carried) no (?:injury )?designation\b",
        r"\bnot (?:listed )?on (?:the |[\w']+ )?(?:final )?(?:week \d+ )?injury report\b",
        r"\bcleared to return (?:from (?:a|an|his|the) (?!concussion evaluation)|for (?:week \d+|"
        r"sunday|monday|thursday|saturday|this|the)|against\b|in week \d+)",
    ),
    "benched": (
        r"\bbenched\b",
        r"\b(?:didn't|did not|never|wouldn't|would not) (?:get|see|receive|touch) "
        r"(?:another|a single|any more|any other|the ball again)",
        r"\b(?:didn't|did not|never) see the field (?:again|the rest of|after|from that point)",
        r"\bsaw his (?:snaps|playing time|role|work(?:load)?|touches|carries) "
        r"(?:dwindle|shrink|diminish|decrease|drop|evaporate|disappear)",
        # "lost a fumble ... and watched Monangai dominate touches": the
        # watcher lost the work (the teammate's lead role is the next phrase).
        r"\bwatched\b(?=\s+(?-i:(?:[A-Z][\w'.\-]+\s+){1,2})(?:dominate|take over|handle|soak up|get))",
        r"\b(?:lost|losing) (?:work|snaps|carries|touches|playing time|his role) (?:to|after)\b",
        r"\b(?:pulled|yanked|sat down) (?:after|following) (?:his|a) (?:lost )?(?:fumble|drop|turnover)",
        r"\bdemoted\b",
        r"\blost (?:his|the) (?:starting|lead|top|no\. 1|first-team) (?:job|role|spot|gig)\b",
    ),
    "committee": (
        r"\bcommittee\b",
        r"\brotat(?:e|es|ed|ing|ion)\b",
        r"\bsplit(?:s|ting)? (?:the )?(?:work(?:load)?|carries|reps|snaps|touches|backfield)\b",
        r"\bshar(?:e|es|ed|ing) (?:the )?(?:backfield|carries|work(?:load)?|snaps|reps|touches)\b",
        r"\btime[- ]?share\b",
        r"\b1a\b",
        # "ride the hot hand": a backfield decided week by week -- not "with
        # Taylor having the hot hand" (the one back who gets the work).
        r"\b(?:rid(?:e|es|ing)|go(?:es|ing)? with|went with|roll(?:s|ing)? with|play(?:s|ing)?|"
        r"feed(?:s|ing)?|follow(?:s|ing)?) the hot hand\b",
        r"\bhot[- ]hand (?:approach|backfield|situation|committee|split)\b",
        r"\bplatoon\b",
        r"\bceded (?:[\w-]+ ){0,4}(?:reps|carries|snaps|touches|work)\b",
    ),
    "lead_role": (
        r"\bfavorite to (?:start|be the starter|lead the backfield|handle (?:the )?(?:lead|most|"
        r"the bulk))\b",
        r"\blead (?:back|role|runner|rusher|ball ?carrier)\b",
        r"\bbell[- ]?cow\b",
        r"\bworkhorse\b",
        r"\bfeatured? (?:back|role)\b",
        r"\b(?:expected|set|slated|in line|poised|going|projected|named) to (?:start|be the "
        r"(?:starter|lead|primary|top|no\. 1))\b(?! (?:backup|reserve|option off the bench))",
        r"\bwill (?:start|be the starter)\b",
        r"\bnamed (?:the )?starter\b",
        r"\b(?:trending toward|in line for|line up for) (?:drawing |making |getting )?(?:the |a )?"
        r"(?:week \d+ )?start\b",
        r"\bmake the (?:week \d+ )?start\b",
        r"\bprimary (?:ball ?carrier|back|option|target|receiver)\b",
        r"\bdominat(?:e|es|ed|ing) (?:the )?(?:touches|carries|backfield (?:work|touches|snaps)|"
        r"work(?:load)?|looks|targets|snaps)\b",
    ),
    "limited_snaps": (
        r"\blimited (?:snaps|snap count|workload|role|reps|number of snaps)\b",
        r"\bon a (?:snap|pitch) count\b",
        r"\bpitch count\b",
        r"\b(?:snap count|workload|snaps|reps) (?:will be |is |could be |may be |being )?"
        r"(?:managed|monitored|limited|restricted)\b",
        r"\bmanag(?:e|ed|ing) (?:his|their) (?:snaps|workload|reps|snap count)\b",
        r"\b(?:well )?(?:under|less than) a full workload\b",
        r"\beas(?:e|ed|ing) (?:\w+ )?back\b",
    ),
    "week_to_week": (
        # An injury measured in weeks -- not a workload that varies "from
        # week to week", a "week-to-week role", "more day-to-day than week-to-week".
        r"(?<!from )(?<!vary )(?<!varies )(?<!varied )(?<!than )(?<!elevated )(?<!significant )"
        r"\bweek[- ]to[- ]week\b(?!\s+(?:role|basis|value|production|usage|floor|outlook|fantasy|"
        r"option|start|play|consistency|volatility|output))",
        r"\b(?:miss(?:es|ing)?|sidelined(?: for)?|out for)\s+(?:multiple|several|a few|"
        r"a couple(?: of)?)\s+(?:more\s+)?(?:games|weeks)\b",
        r"\bmiss(?:es|ing)? consecutive (?:games|weeks|contests)\b",
        r"\bmulti[- ]week (?:absence|recovery|timeline|stint|layoff|injury)\b",
    ),
    # An absence with a length or an end: a number of weeks / games ("miss at
    # least three weeks", "a six-week recovery", "out four to six weeks"), a
    # return week ("eligible to return in Week 8", "expected back Week 9"),
    # a reserve-list placement (IR: at least four games), season-ending.
    # :func:`absence_length` parses the length (``weeks`` / ``return_week``
    # / ``season_ending``); `ros.expected_absence` reads it where the injury
    # feed has no return date.
    "multi_week_absence": (
        rf"\b(?:miss(?:es|ing)?|sidelined(?: for)?|out(?: for)?|absent(?: for)?|shelved(?: for)?)\s+"
        rf"(?:at least\s+|a minimum of\s+|roughly\s+|about\s+|around\s+|another\s+|"
        rf"an additional\s+)?(?:the\s+next\s+|the\s+)?{_NUM}(?:\s*(?:-|to|or)\s*{_NUM})?\s+"
        rf"(?:more\s+|additional\s+)?(?:weeks|games|contests)\b",
        rf"(?<!from a )(?<!from his ){_NUM}(?:[- ]to[- ]{_NUM})?[- ]week (?:recovery|absence|timetable|"
        rf"timeline|stint|layoff|rehab|window)\b",
        r"(?<!last year's )(?<!last season's )(?<!\d{4} )\bseason[- ]ending\b",
        r"\b(?:miss|out for|sidelined for|lost for) the (?:rest|remainder) of the (?:\d{4} )?"
        r"(?:season|campaign|year)\b",
        r"\b(?:out for|miss|lost for) the (?:\d{4} )?season\b(?![- ]?(?:opener|debut|finale))",
        # A placement on injured reserve -- not one that opened the season
        # ("landing on injured reserve to begin the campaign").
        r"(?<!upon )\b(?:placed|placing|place|land(?:s|ed|ing)?|go(?:es|ing)?|went|headed|heading|"
        r"moved|transferred|reverted) (?:on|to|onto|for) (?:the )?(?:practice squad )?"
        r"(?:injured reserve|IR)\b(?![^.;]{0,40}(?:to (?:begin|start|open)|prior to week 1|"
        r"before week 1|before the season))",
        r"\bIR-bound\b",
        # "The Chargers placed Slater (ankle) on injured reserve": his.
        r"\bplaced (?-i:[A-Z][\w.'\-]+)(?: (?-i:[A-Z][\w.'\-]+)){0,2} (?:\([^)]{1,30}\) )?on (?:the )?"
        r"(?:injured reserve|IR)\b",
        r"\b(?:(?:won't|will not|wouldn't) be )?eligible to return (?:in |until |for |by )?"
        r"(?:at least |the )?week \d{1,2}\b",
        r"\bearliest (?:he|she|[A-Z][\w'\-]+) (?:can|could|would be able to) return is week \d{1,2}\b",
        r"\b(?:expected|projected|slated|targeting|aiming) (?:to return|to be back|back|a return) "
        r"(?:in |for |by |around |until )?(?:at least )?week \d{1,2}\b",
    ),
    # A smaller share of the snaps than before, or behind a teammate:
    # out-snapped (passive: his; active, "X out-snapped Ridley": the named
    # player's), a snap share that dropped, a season-low snap share, a
    # reduced / secondary role, worked as the No. 2.
    "snap_share_drop": (
        r"\b(?:was|been|is|got|getting|being) out-?snapped\b",
        r"\bout-?snapped(?=\s+(?-i:[A-Z]))",
        r"\bsnap (?:share|count|rate|percentage)s? (?:dropped|fell|dipped|declined|plummeted|plunged|"
        r"shrank|decreased|slipped)\b",
        r"\b(?:dropped|fell|dipped|slipped|plummeted) to (?:just |only |a season-low )?\d+(?:\.\d+)?"
        r"(?: percent| ?%)?(?: of the)?(?: team's)? (?:offensive )?snaps\b",
        r"\bseason-low (?:\d+(?:\.\d+)? ?(?:percent|%) )?(?:snap share|of (?:the )?(?:offensive )?"
        r"snaps|snap count|offensive snaps|snaps)\b",
        r"\b(?:played|logged|saw|handled) (?:just|only) \d+ (?:of (?:the team's |the )?\d+ )?"
        r"(?:offensive )?snaps\b(?:[^.;]|\.\d){0,40}\bbehind\b",
        r"\b(?:reduced|diminished|decreased|smaller|lesser|shrinking|secondary) role\b",
        r"\b(?:worked|working|served|serving|operated|operating|slotted|relegated) (?:in |as |to )?"
        r"(?:the |a )?(?:no\. 2|no\. 3|second-string|backup|reserve)\b",
    ),
    # Whether he plays is settled on game day: a game-time decision, a
    # status confirmed with the inactives 90 minutes before kickoff.
    # A game designation reported in the news: "was added to the injury
    # report Saturday", "is listed as questionable for Sunday night". Read by
    # `injury_match.designation_cleared_by`: one dated after the team's final
    # report is a later addition, not a leftover (Freiermuth, week 10 2026).
    "designated": (
        r"\badded to (?:the|\w+'s?) injury report\b",
        r"\b(?:listed|designated|tagged) (?:as )?(?:questionable|doubtful)\b",
        r"\b(?:is|was|will be|has been|now) (?:officially )?(?:questionable|doubtful) "
        r"(?:for|to (?:play|suit up|return))\b",
        r"\b(?:carries|carrying|with) (?:a|the) (?:questionable|doubtful) (?:tag|designation)\b",
    ),
    "game_time_decision": (
        r"\bgame-?time decisions?\b",
        r"\b90 minutes before (?:kickoff|the game|game ?time|sunday's|monday's|thursday's|"
        r"saturday's|the \d)",
    ),
    # A reserve-list (IR / PUP / NFI) player whose return has begun: the
    # 21-day practice window opened, designated to return, activated. Not a
    # plain "returned to practice" -- that is `practice_progress`.
    "designated_to_return": (
        r"\bdesignated (?:[\w'.\-()/,]+ ){0,4}(?:for|to) return\b",
        r"\bpractice window\b",
        r"\bactivated (?:[\w'.\-()/]+ ){0,3}(?:from|off) (?:the )?(?:injured reserve|ir\b|pup\b|nfi\b|"
        r"physically unable|reserve)",
        r"\breinstated (?:[\w'.\-()/]+ ){0,3}(?:from|off) (?:the )?(?:injured reserve|ir\b|pup\b|nfi\b|"
        r"reserve)",
    ),
    # Back at practice after missing it ("resumed practicing", "returned to
    # practice"): this week's injury news, not a reserve-list return.
    "practice_progress": (
        r"\b(?:returned|returns) to (?:practice|the practice field)\b",
        r"\bresum(?:ed|es) (?:practicing|practice|on-field work|working out|team drills)\b",
        r"\bback at practice\b",
        r"\b(?:is|was) (?:present|spotted|seen|on the field|spotted participating|seen participating)"
        r" (?:for|at|in) (?:\w+'s )?(?:practice|session)\b(?![^.;]{0,80}\bbut\b)",
        r"\b(?:is|was) (?:taking part|participating) in (?:\w+'s )?(?:padded )?(?:practice|session)\b"
        r"(?![^.;]{0,80}\bbut\b)",
        r"\bpracticed for the first time since\b",
        r"\breturned to the field\b(?= (?:on )?(?:monday|tuesday|wednesday|thursday|friday|saturday))",
    ),
    # Left a game hurt and came back in it: "has returned to Thursday's
    # game", "was able to rejoin the offense", "exited before halftime ...,
    # but the back returned and ...". Not a return from an absence ("returned
    # to action in Week 14"), to practice or to the sideline, and not one he
    # left again in the same sentence (`_RETURN_UNDONE_RE`). Read by
    # `returned_in_game` only: the "Questionable" Sleeper sets for a player
    # who is questionable to return stays after the final whistle (Woody
    # Marks, week 16 2026: back for the second half, 17 carries, still
    # priced as questionable four days later).
    "returned_to_game": (
        r"(?<!from )(?<!of )\breturn(?:ed|ing) to (?:the|a|an|\w+day's|tonight's)(?: week \d+)? "
        r"(?:game|contest|matchup|win|loss|victory|defeat)\b",
        r"\b(?:was|were|been) (?:(?:quickly|subsequently|later|eventually|ultimately|soon|then|"
        r"still|also) )?(?:cleared|able) to (?:return|re-?enter|rejoin|check back in(?:to)?)\b"
        + _NOT_A_GAME_RETURN,
        r"\bmanaged to (?:return|re-?enter)\b" + _NOT_A_GAME_RETURN,
        r"\b(?:received|got|was given|earned) clearance to (?:return|re-?enter)\b"
        + _NOT_A_GAME_RETURN,
        r"\breturn(?:ed|ing)(?: to action| to the field)? (?:for|in|during|early in|late in|"
        r"midway through) the (?:second|third|fourth|2nd|3rd|4th|final|next) "
        r"(?:half|quarter|series|drive|possession)\b",
        r"(?<!may have )(?<!might have )(?<!could have )(?<!would have )"
        r"\bre-?entered (?:the|\w+day's|tonight's) (?:game|contest)\b",
        r"\b(?:is|was) back (?:in|on the field for) (?:the|\w+day's|tonight's) "
        r"(?:game|contest|second half|third quarter|fourth quarter)\b",
        # "..., but the second-year back returned and ...": only after an exit
        # in the same sentence (`_EXIT_RE`, checked in `classify`).
        r"\b(?:but|before|then)\b[^.;,]{0,60}?\breturn(?:ed|ing)\b"
        r"(?!\s+(?:as\b|a\b|an\b|\d|the (?:opening )?(?:kick|punt)|kicks?\b|punts?\b|limited\b|"
        r"full\b))" + _NOT_A_GAME_RETURN,
    ),
    # Left a game and did not come back: "ruled out for the remainder",
    # "did not return", "left the game for good". An in-game ruling, not a
    # verdict on the next game (`ruled_out` leaves "for the rest of" out for
    # that reason) -- but it undoes an earlier return (`returned_in_game`).
    "left_game": (
        r"\bruled out for the (?:rest|remainder|balance)\b",
        r"\b(?:won't|will not|did not|didn't|has not|hasn't|have not|unable to|never) "
        r"return(?:ed)?\b(?!\s+(?:a |an |any |the )?(?:kick|punt)\w*)" + _NOT_A_GAME_RETURN,
        r"\b(?:left|exited|departed)\b[^.;]{0,60}\bfor good\b",
        r"\bdone for the (?:day|night|game|afternoon|evening)\b",
        r"\bcarted (?:off|to the locker room)\b",
    ),
}
# Flags a negation just before the phrase cancels ("won't be benched",
# "isn't expected to start", "hasn't been ruled out", "has yet to be ruled
# out"). `unlikely_to_play` carries its negation in the phrase itself.
NEGATABLE = {"benched", "committee", "lead_role", "limited_snaps", "expected_to_play", "designated",
             "week_to_week", "ruled_out", "designated_to_return", "practice_progress",
             "inactive_healthy_scratch", "multi_week_absence", "snap_share_drop",
             "game_time_decision", "returned_to_game"}
# Flags a question cancels ("who will be the lead runner", "a decision has
# yet to be made regarding whether he will be placed on injured reserve").
QUESTION_FLAGS = {"lead_role", "multi_week_absence", "expected_to_play", "returned_to_game"}
# What makes "..., but he returned" an in-game return: he had left the game
# earlier in the sentence. "left" only as a verb ("left the game", "left in
# the third quarter"), not "left ankle".
_EXIT_RE = re.compile(
    r"\b(?:exit(?:ed|ing)|departed|departure|forced out|knocked out of|carted off|helped off|"
    r"locker room|medical tent|blue tent|questionable to return|evaluated for|"
    r"left (?:the |\w+day's |tonight's |early\b|in the |during |with |after |late |midway |"
    r"briefly\b|for the )|briefly left|"
    r"missed (?:most|part|some|much|a (?:series|drive|few (?:plays|snaps)))\b)", re.I)
_RETURN_TAIL_RE = re.compile(r"^(?:but|before|then)\b", re.I)
# ... and what undoes a return later in the same sentence: "re-entered the
# game but was pulled shortly after and ruled out", "returned in the third
# quarter but then left the game for good", "but he hasn't joined his
# teammates coming out of the locker room".
_RETURN_UNDONE_RE = re.compile(
    r"\b(?:hasn't|has not|didn't|did not|wasn't able|was not able|never|ruled out|for good|"
    r"was pulled|(?:left|exited|departed) again|re-?injur\w+|aggravat\w+|"
    r"(?:taken|went|headed|carted) (?:back )?to the locker room|"
    r"(?:prior to|before) (?:his|a|an|another|suffering|sustaining|injuring|leaving|exiting|"
    r"being|getting)|then (?:left|exited|departed|took)|"
    r"(?:sustained|suffered) (?:a|an|another)|took a (?:big |hard |huge )?(?:shot|hit))\b", re.I)
# A lead role the sentence only asks about ("to get a sense of who among
# the duo will be Chicago's lead runner") is not one.
_QUESTION_RE = re.compile(r"\b(?:who|whether|which|wonder(?:s|ed|ing)?)\b[^.;]*$", re.I)
# "may need a full practice Friday to approach Sunday without a designation",
# "even if he is cleared to return": what would have to happen, not news.
# "the Rams are hoping Adams will be ready to play", "two more opportunities
# this week to ... put himself on track to play" (Diggs, week 16 2026, after
# a DNP): what the team would like, not what is expected.
_HOPE_RE = re.compile(r"\b(?:need(?:s|ed)?\b|in order to|chances? to|"
                      r"opportunit(?:y|ies)(?: [\w']+){0,3} to|"
                      r"could help|try(?:ing)? to|hop(?:e|es|ed|ing|eful)\b(?! and expectation)|"
                      r"even if)\b[^.;]{0,120}$",
                      re.I)
_CONCESSIVE_RE = re.compile(r"^\s*(?:despite|in spite of|although|even though|though)\b[^,;]*$",
                            re.I)
# "whether he will be placed on injured reserve" -- not "Pierce, who was
# placed on IR" (a relative clause).
_WHETHER_RE = re.compile(r"\b(?:whether|wonder(?:s|ed|ing)?)\b[^.;]*$", re.I)
_NEGATION_RE = re.compile(r"(?:\b(?:not|no|never|without|yet to)\b|n't\b)[^.;,]{0,25}$", re.I)
# "Irving wasn't included among the group of players that the Buccaneers
# placed on injured reserve" (week 16 2026: read as his IR stint, four
# games): whatever the relative clause says happened to the others did not
# happen to him. Any flag.
_NOT_AMONG_RE = re.compile(r"(?:\bnot|n't)\s+(?:\w+\s+){0,2}(?:among|one of|part of)\b[^.;]{0,100}$",
                           re.I)
ABSENCE_FIELDS = ("weeks", "weeks_minimum", "return_week", "season_ending")
_COMPILED = {flag: tuple(re.compile(p, re.I) for p in pats) for flag, pats in PATTERNS.items()}

# Conditionals: "if Hall can't go, Allen would be the lead back", "Warren
# could be primed for a workhorse role", "if he's not cleared to play". A
# hit in one is marked ``conditional``: build_index keeps a conditional
# lead role at CONDITIONAL_WEIGHT (the handcuff's path to the job) and drops
# the other conditional role / availability flags. A snap count "if he
# suits up" is still a snap count: limited_snaps, week_to_week and
# practice_progress are read whatever the condition. An absence, a snap
# drop or an activation that would follow ("could play a major role once
# activated from IR", "an absence of four games if he's placed on IR") is
# not one. A hedge that belongs to the phrase ("could be trending toward
# missing") and reported speech ("Bowles said Mayfield would miss three
# weeks") are not conditions.
CONDITIONAL_FLAGS = {"lead_role", "committee", "benched", "ruled_out", "unlikely_to_play",
                     "expected_to_play", "inactive_healthy_scratch", "multi_week_absence",
                     "snap_share_drop", "designated_to_return", "returned_to_game",
                     "left_game"}
CONDITIONAL_KEEP = {"lead_role"}
CONDITIONAL_WEIGHT = 0.5
# "if" / "unless" / "in the event" / "in case" ("a backup plan in case
# Freiermuth is ultimately ruled out") / "assuming" / "should he be" /
# "were he to" before the phrase -- not an indirect question ("it's unclear if", "to see if").
_IF_BEFORE_RE = re.compile(
    r"(?<!unclear )(?<!unknown )(?<!see )(?<!wonder )(?<!determine )(?<!sure )(?<!clear )"
    r"(?<!know )(?<!tell )(?<!ask )(?<!even )"
    r"\b(?:if|unless|in the event|in case(?! you)|assuming|"
    r"should (?:he|[A-Z][a-z]+) (?:\w+ly )?(?:end up )?(?:miss|sit|be)|"
    r"were (?:he|[A-Z][a-z]+) to)\b", re.I)
# "would"/"could"/"potentially" before the phrase in its clause: with an
# "if" after it ("... a workhorse role if Spears is ruled out"), or right
# before it ("would put Thompson on track to play").
_MODAL_RE = re.compile(r"\b(?:would|could|might|potentially)\b", re.I)
_MODAL_NEAR_RE = re.compile(r"\b(?:would|could|might)\b[^,;]{0,40}$", re.I)
_IF_AFTER_RE = re.compile(r"\b(?:if|unless|should he)\b", re.I)
# A condition after the phrase that needs no modal: "poised for a workhorse
# role this weekend assuming Barkley is ruled out".
_STRONG_IF_AFTER_RE = re.compile(r"\b(?:assuming|provided that|so long as)\b", re.I)
# "has been ruled out" (his), not "the Pats ruled out Carlton Davis".
_PASSIVE_END_RE = re.compile(r"\b(?:been|is|was|were|are|be|being|get|got|gets)\s+"
                             r"(?:\w+ly\s+)?$", re.I)
# "before ultimately being ruled out": what came before an outcome.
_BEFORE_BEING_RE = re.compile(r"\b(?:before|prior to|after)\s+(?:\w+\s+)?being\s+$", re.I)
# "X said he got the sense that Smith (hamstring) will not play": a ruling
# phrase under a reporter's impression is a forecast, not the team's
# decision -- `unlikely_to_play` (P(plays) capped), not `ruled_out` (zero).
_IMPRESSION_RE = re.compile(
    r"\b(?:(?:got|get|gets|getting|had|has|have|came away with) (?:the |a |some )?"
    r"(?:sense|impression|feeling|vibe)"
    r"|(?:sounds?|sounded|seems?|seemed|looks?|looked) (?:like|as if|as though)"
    r"|(?:I|we|he|she|they)(?:'d| would) (?:be surprised|guess)|(?:my|our) (?:guess|sense|read|hunch)"
    r"|(?:believes?|believed|thinks?|thought|suspects?|suspected|figures?|speculated?|guess(?:es|ed)?)"
    r"|(?:is|are|was|were) (?:leaning|trending) (?:toward|towards)"
    r")\b[^.;]{0,80}$", re.I)
# "Bowles acknowledged that Mayfield would miss at least three weeks":
# reported speech, a forecast -- not a condition (unless an "if" follows).
_REPORTED_RE = re.compile(r"\b(?:said|says|acknowledged|announced|confirmed|noted|indicated|"
                          r"revealed|relayed|added|expects?|expected)\b(?: that)?[^,;]{0,40}$", re.I)
_CLAUSE_SPLIT_RE = re.compile(r"[;:]|\s--\s|,\s(?:but|and|while|though|although)\s", re.I)
# "Should Brown not be able to suit up versus Indianapolis, Perine could take
# over": an inverted condition opens the sentence, and everything in it hangs
# on it.
_SHOULD_INVERSION_RE = re.compile(r"\s*Should (?:he|she|they|[A-Z][\w'.\-]+)\b")

# --- a note about a game already played, or an absence already over -------
# Notes keep recapping the last game for days after the week rolled over
# (week 16 2026, Tuesday: "as lead back Jahmyr Gibbs was ruled out for Week
# 14", "Lawrence was ruled out in advance of this past Sunday's 16-10 win",
# "With Darius Cooper (knee) inactive, Moore played a season-high 60 percent"
# -- four of the ten availability flags in the index that day). What follows
# the phrase up to the end of its clause, less a trailing "after sitting out
# last week", says which game it is about.
_CLAUSE_END_RE = re.compile(r"[,;:]|\s--\s")
_SUBORDINATE_RE = re.compile(r"\b(?:after|since|following|despite|having|because|when|while|"
                             r"though|although|as|but)\b", re.I)
# ... and for a past-game cue also an "and" ("on track to play and Daniels
# should provide a better floor than he had last week"); a week may stand
# behind one ("a committee of Vaki and Pacheco in the team's Week 14 win").
_COORDINATE_RE = re.compile(r"\band\b", re.I)
_WEEK_REF_RE = re.compile(r"\bweeks? (\d{1,2})\b", re.I)
_PAST_GAME_RE = re.compile(
    r"\b(?:this past|last) (?:sunday|monday|tuesday|wednesday|thursday|friday|saturday|"
    r"week(?:end)?|time out)\b"
    r"|\ba week ago\b|\bthe previous (?:week|game|contest)\b"
    # A result: the game has been played.
    r"|\b\d{1,2}-\d{1,2},? (?:overtime |road |home )?(?:win|loss|victory|defeat|tie|rout|setback)\b"
    r"|\b(?:sunday|monday|tuesday|thursday|friday|saturday)(?: night)?'s (?:overtime |road |home |"
    r"season-opening )?(?:win|loss|victory|defeat|tie|rout|setback)\b", re.I)
# "With Waller (knee) inactive, the Panthers used fewer ...": the main clause
# tells the game in the past tense -- not "..., Tremayne is in line for more".
_RECAP_MAIN_RE = re.compile(
    r",\s+(?:the\s+)?(?-i:[A-Z])[\w'.\-]+(?:\s+(?-i:[A-Z])[\w'.\-]+){0,2}\s+(?:\w+ly\s+)?"
    r"(?:\w+ed|saw|took|got|ran|led|drew|caught|made|had|was|were|went|came|began|became|fell|"
    r"rose|wound|kept|held|did|spent)\b", re.I)
# An absence that is behind him: "returned to action in Week 14 after
# missing two games", "after a three-week absence", "returned from a
# multi-week absence" -- unless the clause looks ahead ("will be eligible to
# return after missing four games").
_ABSENCE_OVER_RE = re.compile(r"\b(?:after|since|following|despite|from|off|ended|ending|snapped|"
                              r"snapping)\s+(?:(?:a|an|his|the|that|their|another)\s+)?"
                              r"(?:\w+ly\s+)?(?:(?:sitting|having sat|being|having been)\s+)?$", re.I)
_ABSENCE_AHEAD_RE = re.compile(r"\b(?:will|would|eligible|can|could|must|required|has to|have to|"
                               r"needs? to|expected|likely|set|slated)\b[^,;]{0,80}$", re.I)
# Flags that carry the week their phrase names (``week``): `build_index`
# drops an availability flag about another week than the current one and a
# role flag about a game two or more weeks back. Not the absence flags: the
# week they name is the return.
WEEK_BOUND_FLAGS = {"ruled_out", "unlikely_to_play", "expected_to_play", "game_time_decision",
                    "lead_role", "committee", "benched", "snap_share_drop", "limited_snaps"}

# The designated-to-return phrases (strict: a reserve-list return), and the
# cues that a player who is out is on his way back: those plus a plain
# return to practice. `projections._teammate_return_games` reads the second
# for a teammate who is unavailable (Out / IR), where "returned to
# practice" is the window opening; `value_trajectory` reads the flags.
DESIGNATED_RE = re.compile("|".join(PATTERNS["designated_to_return"]), re.I)
RETURN_CUE_RE = re.compile("|".join(PATTERNS["designated_to_return"]
                                    + PATTERNS["practice_progress"]), re.I)

# What a flag moves, at full recency weight. ``model_mult`` is on our
# model's share of the blend only (see module doc); ``confidence`` is added
# to the projection's confidence. Heuristic: the blurb history
# (`injury_news_history`, schema v17) had no flagged player-week with a
# trailing rate of 5+ points in 2026 weeks 3-4 (491 unflagged), so there is
# nothing to fit yet. Re-calibrate once it does:
# `python -m evals.backtest.signal_history --db nfl_data.db --season 2026 --truth sleeper`.
EFFECTS: dict[str, dict[str, float]] = {
    "benched": {"model_mult": 0.85, "confidence": -8},
    "committee": {"model_mult": 0.93, "confidence": -5},
    "limited_snaps": {"model_mult": 0.90, "confidence": -5},
    "lead_role": {"model_mult": 1.0, "confidence": 5},
    "week_to_week": {"model_mult": 1.0, "confidence": -5},
    "expected_to_play": {"model_mult": 1.0, "confidence": 5},
    "unlikely_to_play": {"model_mult": 1.0, "confidence": -5},
    "ruled_out": {"model_mult": 1.0, "confidence": -5},
    "designated_to_return": {"model_mult": 1.0, "confidence": 0},
    "practice_progress": {"model_mult": 1.0, "confidence": 0},
    "inactive_healthy_scratch": {"model_mult": 1.0, "confidence": 0},
    # Priced through the absence window (`ros.expected_absence`), not here.
    "multi_week_absence": {"model_mult": 1.0, "confidence": -5},
    # A share of the snaps that fell: the trailing volume overstates him.
    "snap_share_drop": {"model_mult": 0.92, "confidence": -5},
    "game_time_decision": {"model_mult": 1.0, "confidence": -3},
    # Information for the designation reading only; the status prices it.
    "designated": {"model_mult": 1.0, "confidence": 0},
    "returned_to_game": {"model_mult": 1.0, "confidence": 0},
    "left_game": {"model_mult": 1.0, "confidence": 0},
}
# Flags whose multiplier `role_shift`'s lost role already prices (the model
# reweights its volume from the break week): confidence only then.
ROLE_LOSS_FLAGS = {"benched", "committee", "snap_share_drop"}
# Availability flags: they say nothing about a player already listed Out.
AVAILABILITY_FLAGS = {"expected_to_play", "unlikely_to_play", "ruled_out", "game_time_decision"}
# Flags about one week's game (read from this week's items only): the
# availability flags, a return to practice, a healthy scratch.
GAME_FLAGS = AVAILABILITY_FLAGS | {"practice_progress", "inactive_healthy_scratch", "designated"}
MIN_MODEL_MULT = 0.80
MAX_CONFIDENCE_SWING = 10

# Role security (waivers, drops): points per flag at full recency weight,
# plus the role read and the teammate context. Positive is a role that is
# growing or safe, negative one that is shrinking or borrowed.
SECURITY_POINTS: dict[str, float] = {
    "lead_role": 1.0,
    "committee": -1.0,
    "benched": -1.5,
    "limited_snaps": -0.5,
    "week_to_week": -0.5,
    "multi_week_absence": -0.5,
    "snap_share_drop": -1.0,
}
ROLE_TREND_POINTS = {"role_up": 1.0, "role_down": -1.0}
# Volume borrowed from a teammate who is out now (inherited) or was out for
# part of his window and is back or due back (returning teammates).
BORROWED_POINTS = -1.0
SECURITY_RANGE = 2.0

# Not after an initial ("Patriots activated A.J. Brown (ankle) from injured
# reserve", "J. Smith").
_SENTENCE_RE = re.compile(r"(?<=[.!?;])(?<![Nn]o\.)(?<!\.[A-Z]\.)(?<!\s[A-Z]\.)(?<!^[A-Z]\.)\s+")
# Quotation marks around a quoted word ("only an \"outside chance\" of
# playing", 'appears "unlikely" to play') would break the phrase patterns.
_QUOTES_RE = re.compile("[\"\u201c\u201d]")
# The NFL week rolls over on Tuesday morning (US Eastern): availability
# flags from before it are about last week's game.
WEEK_ROLLOVER_WEEKDAY = 1  # Tuesday
WEEK_ROLLOVER_HOUR_UTC = 9
# News within this long of a kickoff is about that game: the in-game notes
# ("questionable to return", "ruled out for the rest of the game"), overtime
# and the first recap. Once the game is over an availability flag from before
# this cut-off is history (`played_games`).
GAME_NEWS_SPAN = timedelta(hours=4)
# How many weeks back `played_games` looks for a team's last game: a bye plus
# the week before it, inside MAX_AGE_DAYS.
_PLAYED_LOOKBACK_WEEKS = 2
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]+")


def _norm(name: str | None) -> str:
    from .opportunity_tools import norm_name
    return norm_name(name or "")


def _last_name(name: str | None) -> str:
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    while len(parts) > 1 and parts[-1].lower().strip(".") in ("jr", "sr", "ii", "iii", "iv", "v"):
        parts.pop()
    return parts[-1].lower() if parts else ""


def _parse_date(value) -> datetime | None:
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def recency_weight(reported, now: datetime | None = None) -> float:
    """0..1: the blurb's weight by age (``UNDATED_WEIGHT`` when undated)."""
    when = _parse_date(reported)
    if when is None:
        return UNDATED_WEIGHT
    age = max(0.0, ((now or datetime.now(UTC)) - when).total_seconds() / 86400)
    if age > MAX_AGE_DAYS:
        return 0.0
    return round(0.5 ** (age / HALF_LIFE_DAYS), 3)


# "with CB Quinyon Mitchell (quad) ruled out and DT Jalen Carter (neck) deemed
# doubtful": first and last name right before the phrase, introduced by the
# position or followed by the injury. A last name alone ("Noku (shoulder)")
# may be the owner's, misspelled.
_POSITION = (r"(?:QB|RB|FB|WR|TE|OL|OT|LT|RT|OG|LG|RG|C|DL|DE|DT|NT|EDGE|LB|ILB|OLB|MLB|DB|CB|S|FS"
             r"|SS|K|PK|P|LS|(?i:quarterback|(?:running |defensive |full|corner|line|tail)back"
             r"|wide receiver|wideout|receiver|tight end|tackle|guard|defensive end|center|lineman"
             r"|edge rusher|pass rusher|safety|kicker|punter))")
_FULL_NAME = (r"[A-Z][\w.'\-]+\s+(?:St\.\s+)?[A-Z][\w.'\-]+"
              r"(?:\s+(?:Jr\.?|Sr\.?|II|III|IV|V))?")
_INJURY_NOTE = r"\s*\([^()]{1,30}\)"
_STRANGER_RE = re.compile(
    rf"(?:\b{_POSITION}\s+(?P<titled>{_FULL_NAME})(?:{_INJURY_NOTE})?"
    rf"|(?<![\w.'\-])(?P<injured>{_FULL_NAME}){_INJURY_NOTE})"
    r"(?:\s+(?:is|was|has|have|been|being|be|are|were|also|already|officially|both|all|now"
    r"|still|deemed|considered|listed|as|declared|expected|to|will|remains?|likely))*\s*\Z")


def _stranger(before: str, names: dict[str, str | None], owner_last: str) -> bool:
    """Whether the phrase follows a player who is neither the blurb's owner
    nor a known teammate: an opponent, or a position without fantasy
    relevance."""
    m = _STRANGER_RE.search(before) if owner_last else None
    if not m:
        return False
    words = [re.sub(r"'s?$", "", w.lower())
             for w in _WORD_RE.findall(m.group("titled") or m.group("injured"))]
    return not any(w == owner_last or w in names for w in words)


def _subject(before: str, owner: str, names: dict[str, str | None],
             owner_last: str = "") -> str | None:
    """Whose clause it is: the last known last name before the phrase in the
    sentence (``names``: last name -> player key, None when two teammates
    share it), else the blurb's owner. None when that name is ambiguous, or
    when the phrase follows a player who is not on the team's list."""
    if _stranger(before, names, owner_last):
        return None
    last: str | None = owner
    prev = ""
    for m in _WORD_RE.finditer(before):
        word = m.group(0).lower()
        word = word[:-2] if word.endswith("'s") else word.rstrip("'")
        full, prev = f"{prev} {word}", word
        if names.get(full):  # "Lamar Jackson" settles a shared last name
            last = names[full]
            continue
        if word not in names and word != owner_last:
            continue
        if not m.group(0)[0].isupper():
            continue  # "the young wide receiver" is not Dareke Young
        # "head coach Ben Johnson": a coach who shares a player's name.
        if re.search(r"\bcoach\s+\w+\s*$", before[:m.start()], re.I):
            continue
        last = owner if word == owner_last else names[word]
    return last


# ... also "their workhorse running back in Kenneth Walker" -- not "lead
# back in Dowdle's absence".
_TITLE_NAME_RE = re.compile(r"\s+(?:running back\s+|RB\s+|back\s+)?"
                            r"(?:in\s+(?!\S+'s\b)(?!\S+\s+\S+'s\b))?"
                            r"((?-i:[A-Z][\w.'\-]+))(?:\s+((?-i:[A-Z][\w.'\-]+)))?")


# "The Pats also ruled out fellow starting CB Carlton Davis": the named
# player after an active "ruled out", within a few words (up to the first
# comma or parenthesis).
_CAP_WORD_RE = re.compile(r"(?-i:[A-Z][\w.'\-]+)")


def _object_subject(after: str, names: dict[str, str | None]) -> str | None:
    """The known player named right after a phrase ("ruled out X")."""
    head = re.split(r"[,(;]", after, maxsplit=1)[0][:60]
    words = [w.rstrip(".") for w in _CAP_WORD_RE.findall(head)]
    for a, b in itertools.pairwise(words):
        if names.get(f"{a} {b}".lower()):
            return names[f"{a} {b}".lower()]
    for w in words:
        key = re.sub(r"'s?$", "", w.lower())
        if names.get(key):
            return names[key]
    return None


def _object_subjects(after: str, names: dict[str, str | None]) -> list[str]:
    """Every known player named right after a phrase ("a committee of Vaki
    and Pacheco", "a timeshare between Jones and Jordan Mason")."""
    head = re.split(r"[,(;]", after, maxsplit=1)[0][:60]
    words = [w.rstrip(".") for w in _CAP_WORD_RE.findall(head)]
    found: list[str] = []
    paired: set[int] = set()
    for i, (a, b) in enumerate(itertools.pairwise(words)):
        key = names.get(f"{a} {b}".lower())
        if key:
            found.append(key)
            paired.update((i, i + 1))
    for i, w in enumerate(words):
        key = None if i in paired else names.get(re.sub(r"'s?$", "", w.lower()))
        if key and key not in found:
            found.append(key)
    return found


def _title_subject(after: str, names: dict[str, str | None]) -> str | None:
    """A role named as a title before the player ("bell-cow running back
    Jonathan Taylor", "lead back Breece Hall"): the player right after it."""
    m = _TITLE_NAME_RE.match(after)
    if not m:
        return None
    first, last = m.group(1).rstrip("."), (m.group(2) or "").rstrip(".")
    if last and names.get(f"{first} {last}".lower()):
        return names[f"{first} {last}".lower()]
    for word in (last, first):
        key = re.sub(r"'s?$", "", (word or "").lower())
        if key and names.get(key):
            return names[key]
    return None


def _conditional(sentence: str, start: int, end: int) -> bool:
    """Whether the phrase at ``sentence[start:end]`` is inside a condition
    (see ``CONDITIONAL_FLAGS``)."""
    before, after = sentence[:start], sentence[end:]
    if _IF_BEFORE_RE.search(before) or _SHOULD_INVERSION_RE.match(sentence):
        return True
    clause = _CLAUSE_SPLIT_RE.split(before)[-1]
    next_clause = _CLAUSE_SPLIT_RE.split(after)[0]
    if _STRONG_IF_AFTER_RE.search(next_clause):
        return True
    if _IF_AFTER_RE.search(next_clause) and _MODAL_RE.search(clause):
        return True
    # "could be trending toward missing": the hedge is the phrase's own.
    if sentence[start:end].lower().startswith("trending"):
        return False
    modal = _MODAL_NEAR_RE.search(clause)
    return bool(modal and not _REPORTED_RE.search(clause[:modal.start()]))


def _event_window(after: str) -> str:
    """What follows a phrase and still belongs to it: up to the end of its
    clause, less a subordinate tail ("... Sunday after sitting out last week")."""
    head = _CLAUSE_END_RE.split(after, maxsplit=1)[0]
    return _SUBORDINATE_RE.split(head, maxsplit=1)[0]


def _past_game(phrase: str, before: str, after: str) -> bool:
    """Whether an availability phrase is about a game already played."""
    if _PAST_GAME_RE.search(_COORDINATE_RE.split(_event_window(after), maxsplit=1)[0]):
        return True
    return bool(phrase.lower().endswith("inactive") and re.match(r"\s*with\b", before, re.I)
                and _RECAP_MAIN_RE.match(after))


def _named_week(phrase: str, after: str) -> int | None:
    """The NFL week a phrase names ("ruled out for Week 14", "set to miss
    Week 5"), None when it names none."""
    m = _WEEK_REF_RE.search(phrase) or _WEEK_REF_RE.search(_event_window(after))
    return int(m.group(1)) if m and 1 <= int(m.group(1)) <= 22 else None


def _absence_over(before: str, phrase: str = "") -> bool:
    """Whether an absence phrase looks back on one that has ended. A
    season-ending injury only when he came back from it ("returned this
    season from a season-ending ACL injury"): "after his season-ending
    surgery" is still the absence."""
    if re.match(r"season[- ]ending", phrase, re.I):
        return bool(re.search(r"\b(?:from|off)\s+(?:a|an|his|the|that)\s+$", before, re.I))
    return bool(_ABSENCE_OVER_RE.search(before)) and not _ABSENCE_AHEAD_RE.search(before)


def classify(text: str | None, owner: str = "", names: dict[str, str | None] | None = None,
             owner_last: str = "") -> list[dict]:
    """``[{flag, about, snippet, conditional?}]`` for one blurb.

    `owner` is the key of the player the blurb is filed under (his last name
    `owner_last`); `names` maps his teammates' last names to their keys
    (None for a name two of them share), for attribution. Without `names`
    everything is the owner's; a clause about an ambiguous name is dropped.
    A role named as a title ("bell-cow running back Jonathan Taylor") is the
    named player's. A hit inside a condition ("if Hall can't go, Allen would
    be the lead back") carries ``conditional: True`` (``CONDITIONAL_FLAGS``);
    an unconditional hit of the same flag and player replaces it. An
    availability phrase about a game already played and an absence that is
    over are not hits; a phrase that names its week carries ``week``
    (``WEEK_BOUND_FLAGS``) for :func:`build_index` to hold against the
    current one.
    """
    names = names or {}
    out: list[dict] = []
    seen: dict[tuple[str, str], dict] = {}
    text = _QUOTES_RE.sub("", (text or "").replace("\u2019", "'"))
    for sentence in _SENTENCE_RE.split(text):
        taken: list[tuple[int, int]] = []
        for flag, pats in _COMPILED.items():
            for pat in pats:
                for m in pat.finditer(sentence):
                    if any(a < m.end() and m.start() < b for a, b in taken):
                        continue  # a more specific flag owns this span
                    before = sentence[:m.start()]
                    if _NOT_AMONG_RE.search(before):
                        taken.append((m.start(), m.end()))
                        continue
                    if flag in QUESTION_FLAGS and (_QUESTION_RE if flag == "lead_role"
                                                   else _WHETHER_RE).search(before):
                        taken.append((m.start(), m.end()))
                        continue
                    if flag in ("expected_to_play", "unlikely_to_play") and (
                            _CONCESSIVE_RE.search(before) or _HOPE_RE.search(before)):
                        # "Despite saying he feels ready to play, the team
                        # determined he needs more time": what the clause
                        # concedes is what the sentence overrules.
                        taken.append((m.start(), m.end()))
                        continue
                    if flag in ("ruled_out", "expected_to_play") and _BEFORE_BEING_RE.search(before):
                        taken.append((m.start(), m.end()))
                        continue
                    if flag == "limited_snaps" and _practice_reps(m.group(0), sentence):
                        # "could have his reps managed Thursday and/or
                        # Friday", "his practice reps monitored": the week's
                        # practice, not a snap count on game day (Burrow,
                        # Evans, week 14 2026).
                        taken.append((m.start(), m.end()))
                        continue
                    if flag == "committee" and _USAGE_UP_RE.search(sentence):
                        # "excited about someone dictating the rotation",
                        # "the potential usage increase": a bigger share, not
                        # a split (Hampton, week 10 2026).
                        taken.append((m.start(), m.end()))
                        continue
                    if flag == "left_game" and any(
                            p.search(sentence, m.end()) for p in _COMPILED["returned_to_game"]):
                        # "Despite being carted off at one point, Burks was
                        # cleared to return": he came back.
                        continue
                    if flag == "returned_to_game" and (
                            _RETURN_UNDONE_RE.search(sentence[m.end():])
                            or (_RETURN_TAIL_RE.match(m.group(0)) and not _EXIT_RE.search(before))):
                        # "..., but he returned to form": no exit before it;
                        # "returned ... but then left for good": undone.
                        continue
                    impression = flag == "ruled_out" and bool(_IMPRESSION_RE.search(before))
                    if flag in NEGATABLE and _NEGATION_RE.search(before):
                        if flag == "expected_to_play":
                            flag_out = "unlikely_to_play"
                        else:
                            taken.append((m.start(), m.end()))
                            continue
                    else:
                        flag_out = "unlikely_to_play" if impression else flag
                    taken.append((m.start(), m.end()))
                    after = sentence[m.end():]
                    if flag_out in AVAILABILITY_FLAGS and _past_game(m.group(0), before, after):
                        continue  # a recap, not this week's game
                    if flag_out in ("multi_week_absence", "week_to_week") \
                            and _absence_over(before, m.group(0)):
                        continue  # "after missing two games": he is back
                    named_week = (_named_week(m.group(0), after)
                                  if flag_out in WEEK_BOUND_FLAGS else None)
                    about, shared = None, []
                    if flag_out == "lead_role":
                        about = _title_subject(sentence[m.end():], names)
                        if about is not None:
                            # "lead back Jahmyr Gibbs was ruled out for Week
                            # 14": the title is not that week's.
                            named_week = None
                    elif flag_out == "committee" and (of := re.match(
                            r"\s+(?:of|between|made up of|consisting of)\s+", after, re.I)):
                        # "a committee of Vaki and Pacheco while Gibbs was
                        # sidelined": theirs, each of them, not the back
                        # named before it.
                        found = _object_subjects(after[of.end():], names)
                        about, shared = (found[0], found[1:]) if found else (None, [])
                    elif flag_out == "multi_week_absence" and re.match(
                            r"placed (?-i:[A-Z])", m.group(0), re.I):
                        about = _object_subject(m.group(0)[len("placed"):], names)
                    elif flag_out == "ruled_out" and m.group(0).lower() == "ruled out" \
                            and not _PASSIVE_END_RE.search(before):
                        about = _object_subject(sentence[m.end():], names)
                    elif flag_out == "snap_share_drop" and _ACTIVE_OUTSNAP_RE.match(m.group(0)):
                        # "Ayomanor out-snapped Ridley": Ridley's drop.
                        about = _title_subject(sentence[m.end():], names)
                        if about is None:
                            continue
                    about = about or _subject(before, owner, names, owner_last)
                    if about is None:
                        continue
                    length = (absence_length(m.group(0))
                              if flag_out == "multi_week_absence" else {})
                    conditional = (flag_out in CONDITIONAL_FLAGS
                                   and _conditional(sentence, m.start(), m.end()))
                    activated = (flag_out == "designated_to_return" and not conditional
                                 and bool(_ACTIVATION_RE.match(m.group(0)))
                                 and not _NOT_YET_RE.search(before))
                    # "expected to start in Week 15": one game's start.
                    one_game = flag_out == "lead_role" and "start" in m.group(0).lower()
                    for who in (about, *shared):
                        prior = seen.get((flag_out, who))
                        if prior is not None and (conditional or not prior.get("conditional")):
                            if length and not conditional:
                                _merge_length(prior, length)
                            if activated:
                                prior["activated"] = True
                            continue
                        hit = {"flag": flag_out, "about": who, "snippet": sentence.strip()[:240],
                               **({"week": named_week} if named_week else {}),
                               **({"one_game": True} if one_game and named_week else {}),
                               **({"conditional": True} if conditional else {}),
                               **({"activated": True} if activated else {}), **length}
                        if prior is not None:
                            out.remove(prior)
                        seen[(flag_out, who)] = hit
                        out.append(hit)
    return out


_ACTIVE_OUTSNAP_RE = re.compile(r"out-?snapped$", re.I)
# A limited_snaps hit about practice reps rather than game snaps.
_GAME_SNAP_WORDS_RE = re.compile(r"\b(?:snaps?|snap count|pitch count)\b", re.I)
_PRACTICE_CONTEXT_RE = re.compile(
    r"\b(?:practices?|practic(?:ed|ing)|walk-?through|session|during the week|week of prep|prep|"
    r"participation|participant|procedural)\b"
    # A weekday is practice unless it names the game ("Thursday night",
    # "Monday's game").
    r"|\b(?:monday|tuesday|wednesday|thursday|friday)\b(?!(?:'s)? (?:night|game|contest|matchup))",
    re.I)


def _practice_reps(phrase: str, sentence: str) -> bool:
    """Whether a limited_snaps phrase is about the week's practice reps: it
    names reps / a workload (not snaps or a pitch count) and the sentence is
    about practice or a practice day."""
    if _GAME_SNAP_WORDS_RE.search(phrase):
        return False
    return bool(re.search(r"\bpractice reps\b", sentence, re.I)
                or _PRACTICE_CONTEXT_RE.search(sentence))


# A sentence about a bigger share for him, where "rotation" / "split" is the
# thing he is taking over: not a committee.
_USAGE_UP_RE = re.compile(
    r"\b(?:more|increased?|increasing|bigger|larger|expanded|uptick|bump|boost)\b[^.;]{0,25}"
    r"\b(?:touches|carries|work(?:load)?|snaps|usage|role|opportunities)\b"
    r"|\busage increase\b|\bdictat\w* the rotation\b", re.I)
# A designated_to_return hit that says the activation happened ("the
# Patriots activated Brown (ankle) from injured reserve Saturday", "Brown was
# activated from IR this week"): he is back on the active roster, whatever
# Sleeper's injury_status still says. Not a window opening, not a forecast
# ("will likely be activated", "expected to be activated", "once
# activated"), not a condition ("assuming he's activated": `_conditional`).
_ACTIVATION_RE = re.compile(r"(?:activated|reinstated)\b", re.I)
_NOT_YET_RE = re.compile(r"\b(?:be|will|would|could|might|may|can|once|until|unless|whether|"
                         r"if|assuming|expects?|expected|plans?|planning|hopes?|hoping)\b"
                         r"[^.;,]{0,30}$", re.I)
# A placement back on a reserve list after an activation undoes it ("a
# four-game absence" does not).
_PLACED_RE = re.compile(r"\b(?:placed|plac(?:es|ing)|moved|transferred|reverted)\b[^.;]{0,40}"
                        r"\b(?:injured reserve|IR|reserve|PUP|NFI)\b", re.I)
# How long an activation in the news overrides a stale reserve status.
ACTIVATION_MAX_AGE_DAYS = 7.0


def activation_in(text: str | None) -> bool:
    """Whether a report text says the player was activated from a reserve
    list (IR / PUP / NFI) -- the text is about the player it is filed under."""
    return any(h.get("activated") for h in classify(text, "player")
               if h["about"] == "player")


def reserve_lifted(flags: list[dict] | None, now: datetime | None = None) -> bool:
    """Whether the news (``news_flags``) says the player was activated from a
    reserve list in the last ``ACTIVATION_MAX_AGE_DAYS``, with no reserve
    placement reported since. A stale IR / PUP status from Sleeper then
    must not price him as out: the injury report's game designation does."""
    now = now or datetime.now(UTC)

    def _dates(match) -> list[datetime]:
        return [d for f in flags or [] if not f.get("conditional") and match(f)
                and (d := _parse_date(f.get("date_reported"))) is not None]

    activated = [d for d in _dates(lambda f: f.get("flag") == "designated_to_return"
                                   and f.get("activated"))
                 if (now - d).total_seconds() <= ACTIVATION_MAX_AGE_DAYS * 86400]
    if not activated:
        return False
    newest = max(activated)
    placed = _dates(lambda f: f.get("flag") == "multi_week_absence"
                    and _PLACED_RE.search(f.get("snippet") or ""))
    return not any(d > newest for d in placed)


# "is not on the final injury report", "doesn't have a designation for
# Sunday", "carries no injury designation", "was removed from the injury
# report": the team gave him no game designation. Narrower than
# ``expected_to_play`` (which also fires for "expected to play despite the
# questionable tag", a designation that stands).
_NO_DESIGNATION_RE = re.compile(
    r"\b(?:not|isn't|wasn't) (?:listed )?on (?:the|\w+'s?) (?:final )?injury report\b"
    r"|\b(?:doesn't|does not|did not|didn't|won't|will not) (?:have|carry|receive|get) (?:an? )?"
    r"(?:injury |game )?designation\b"
    r"|\b(?:has|carries|with|received?) no (?:injury |game )?designation\b"
    r"|\b(?:removed|taken off|off) (?:of )?(?:the|\w+'s?) injury report\b"
    r"|\bavoid(?:ed|s)? an? (?:injury |game )?designation\b", re.I)
# How fresh that news must be: the current game week only.
NO_DESIGNATION_MAX_AGE_DAYS = 4
_LATER_DOUBT = ("unlikely_to_play", "ruled_out", "game_time_decision")


def designation_cleared(flags: list[dict] | None, now: datetime | None = None) -> bool:
    """Whether fresh news (``news_flags``) says the team gave him no game
    designation -- "not on the final injury report" -- with no doubt reported
    since. A Sleeper "Questionable" left over from earlier in the week is
    then stale (see `injury_match.resolve_injury`)."""
    now = now or datetime.now(UTC)
    cleared = [d for f in flags or [] if f.get("flag") == "expected_to_play" and not f.get("conditional")
               and _NO_DESIGNATION_RE.search(f.get("snippet") or "")
               and (d := _parse_date(f.get("date_reported"))) is not None
               and 0 <= (now - d).total_seconds() <= NO_DESIGNATION_MAX_AGE_DAYS * 86400]
    if not cleared:
        return False
    newest = max(cleared)
    doubt = [d for f in flags or [] if f.get("flag") in _LATER_DOUBT and not f.get("conditional")
             and (d := _parse_date(f.get("date_reported"))) is not None]
    return not any(d > newest for d in doubt)


# What reopens the question after an in-game return: the days after brought
# a doubt of their own, or -- from the return note on, the note itself
# included -- he left again or was ruled out.
_RETURN_DOUBT = ("game_time_decision", "designated", "week_to_week", "multi_week_absence")
_RETURN_UNDONE = ("left_game", "ruled_out", "unlikely_to_play")


def returned_in_game(flags: list[dict] | None, since) -> bool:
    """Whether the news says he left his team's last game hurt and came back
    in it: a ``returned_to_game`` note dated from that kickoff on (``since``,
    a datetime or ISO string), not undone by him leaving again
    (``left_game``, a ruling) and with no doubt reported after it. The
    "Questionable" Sleeper set while he was questionable to return is then
    about a question that game answered (see `injury_match.resolve_injury`)."""
    start = since if isinstance(since, datetime) else _parse_date(since)
    if start is None:
        return False

    def dated(names) -> list[datetime]:
        return [d for f in flags or [] if f.get("flag") in names and not f.get("conditional")
                and (d := _parse_date(f.get("date_reported"))) is not None]

    back = [d for d in dated(("returned_to_game",)) if d >= start]
    if not back:
        return False
    newest = max(back)
    return not (any(d > newest for d in dated(_RETURN_DOUBT))
                or any(d >= newest for d in dated(_RETURN_UNDONE)))


_RETURN_WEEK_RE = re.compile(r"\bweek (\d{1,2})\b", re.I)
_COUNT_RE = re.compile(rf"\b({_NUM})(?:\s*(?:-|to|or)\s*({_NUM}))?[\s-]+(?:more\s+|additional\s+)?"
                       r"(?:weeks?|games?|contests?)\b", re.I)
_IR_RE = re.compile(r"\b(?:injured reserve|IR)\b|\bIR-bound\b", re.I)
_SEASON_LONG_RE = re.compile(r"season[- ]ending|(?:rest|remainder) of the|"
                             r"(?:out for|miss|lost for) the (?:\d{4} )?season", re.I)
# The NFL minimum stint on injured reserve (`ros.IR_MIN_WEEKS`).
IR_MIN_GAMES = 4
SEASON_ENDING_GAMES = 99


def _number(word: str | None) -> int | None:
    if not word:
        return None
    word = word.lower()
    return int(word) if word.isdigit() else _NUMBER_WORDS.get(word)


def absence_length(phrase: str) -> dict:
    """What a ``multi_week_absence`` phrase says about the length:
    ``{weeks}`` (the longer end of a range; games and weeks alike),
    ``{return_week}`` (the NFL week he is due back), ``{season_ending:
    True}``, or ``{weeks: IR_MIN_GAMES, weeks_minimum: True}`` for a
    reserve-list placement without a number."""
    if _SEASON_LONG_RE.search(phrase):
        return {"season_ending": True}
    if m := _RETURN_WEEK_RE.search(phrase):
        return {"return_week": int(m.group(1))}
    if m := _COUNT_RE.search(phrase):
        n = max(x for x in (_number(m.group(1)), _number(m.group(2))) if x is not None)
        if 0 < n <= 18:
            return {"weeks": n}
    if _IR_RE.search(phrase):
        return {"weeks": IR_MIN_GAMES, "weeks_minimum": True}
    return {}


def _merge_length(hit: dict, length: dict) -> None:
    """Fold a second reading of the same absence into `hit`: season-ending
    and a return week are kept, and a stated count replaces a bare reserve
    minimum or a shorter count."""
    if length.get("season_ending"):
        hit["season_ending"] = True
    if length.get("return_week"):
        hit["return_week"] = max(int(hit.get("return_week") or 0), length["return_week"])
    if length.get("weeks"):
        weaker = hit.get("weeks_minimum") and not length.get("weeks_minimum")
        if not hit.get("weeks") or weaker or length["weeks"] > hit["weeks"]:
            hit["weeks"] = length["weeks"]
            if length.get("weeks_minimum"):
                hit["weeks_minimum"] = True
            else:
                hit.pop("weeks_minimum", None)


def absence_weeks(flags: list[dict] | None, today=None,
                  season_week: int | None = None) -> tuple[int | None, str | None]:
    """``(games_out_from_this_week, reason)`` from the parsed
    ``multi_week_absence`` flags (:func:`absence_length`), counted from each
    report's date: "miss three weeks" reported nine days ago is two more,
    and never fewer than one. A return week needs `season_week`. ``(None,
    None)`` when no flag states a length; the longest reading wins (as in
    `ros.expected_absence`: an optimistic return is the costly error)."""
    today = today or datetime.now(UTC).date()
    if isinstance(today, datetime):
        today = today.date()
    best: tuple[int, str] | None = None
    for f in flags or []:
        if f.get("flag") != "multi_week_absence" or f.get("conditional"):
            continue
        when = _parse_date(f.get("date_reported"))
        elapsed = max(0, (today - when.date()).days // 7) if when else 0
        n, why = None, None
        if f.get("season_ending"):
            n, why = SEASON_ENDING_GAMES, "season-ending"
        elif f.get("return_week") and season_week:
            n, why = int(f["return_week"]) - int(season_week), f"due back week {f['return_week']}"
        elif f.get("weeks"):
            n = int(f["weeks"]) - elapsed
            why = (f"at least {f['weeks']} games on IR" if f.get("weeks_minimum")
                   else f"{f['weeks']} weeks") + (f", {elapsed} since reported" if elapsed else "")
        if n is None:
            continue
        n = max(1, n)
        if best is None or n > best[0]:
            best = (n, f"news: {why} (\"{(f.get('snippet') or '')[:90]}\")")
    return best if best else (None, None)


def week_start(now: datetime | None = None) -> datetime:
    """When the current NFL week began: the last Tuesday rollover."""
    from datetime import timedelta
    now = now or datetime.now(UTC)
    now = now if now.tzinfo else now.replace(tzinfo=UTC)
    start = (now - timedelta(days=(now.weekday() - WEEK_ROLLOVER_WEEKDAY) % 7)).replace(
        hour=WEEK_ROLLOVER_HOUR_UTC, minute=0, second=0, microsecond=0)
    return start if start <= now else start - timedelta(days=7)


def text_key(text: str | None) -> str:
    """A note's identity across sources: its first words, normalized."""
    words = re.findall(r"[a-z0-9]+", _QUOTES_RE.sub("", (text or "").lower()))
    return " ".join(words[:30])


def news_rows(items: list[dict] | None) -> list[dict]:
    """``player_news`` rows in the shape :func:`build_index` reads."""
    from .news_sources import item_text
    out = []
    for it in items or []:
        text = item_text(it)
        if not text or not it.get("player_name"):
            continue
        out.append({"player_name": it["player_name"], "team_id": it.get("team"),
                    "text": text, "date_reported": it.get("published_at") or it.get("recorded_at"),
                    "source": it.get("source"), "url": it.get("url"),
                    "headline": it.get("headline")})
    return out


def recent_news(db, now: datetime | None = None, teams: list[str] | None = None) -> list[dict]:
    """The stored news items young enough to be read (``MAX_AGE_DAYS``), as
    :func:`build_index` rows. [] without a database or the table."""
    from datetime import timedelta
    if db is None or not hasattr(db, "get_player_news"):
        return []
    since = ((now or datetime.now(UTC)) - timedelta(days=MAX_AGE_DAYS)).isoformat()
    try:
        return news_rows(db.get_player_news(since=since, teams=teams))
    except Exception as e:
        logger.debug(f"stored news unavailable: {e}")
        return []


# Reading every stored item takes a few hundred milliseconds (~1000 items, a
# week in season) and a weekly briefing projects several rosters: the index
# is reused while neither the reports nor the news changed, for this long.
INDEX_CACHE_SECONDS = 300
_index_cache: dict = {}


def index_for(db, rows: list[dict] | None) -> dict[tuple[str, str], list[dict]]:
    """:func:`build_index` over the report rows and the stored news, now;
    cached ``INDEX_CACHE_SECONDS`` per database while both are unchanged."""
    import time
    news = recent_news(db)
    rows = rows or []
    week = current_week(db)
    played = played_games(db)
    key = (str(getattr(db, "db_path", id(db))), week, len(rows),
           max((str(r.get("updated_at") or r.get("date_reported") or "") for r in rows),
               default=""),
           len(news), max((str(n.get("date_reported") or "") for n in news), default=""),
           # a game that ended since: its availability flags are history now
           len(played), max((cut.isoformat() for cut, _ in played.values()), default=""))
    hit = _index_cache.get("entry")
    if hit and hit[0] == key and time.monotonic() - hit[1] < INDEX_CACHE_SECONDS:
        return hit[2]
    index = build_index(rows, news=news, week=week, played=played)
    _index_cache["entry"] = (key, time.monotonic(), index)
    return index


def current_week(db, now: datetime | None = None) -> int | None:
    """The NFL week the cached schedule says it is (the first one with a
    game still to finish), for :func:`build_index`; None without a schedule."""
    try:
        from .week_context import infer_from_schedule
        got = infer_from_schedule(db, now)
    except Exception as e:
        logger.debug(f"current week unavailable: {e}")
        return None
    return int(got[1]) if got else None


def played_games(db, now: datetime | None = None) -> dict[str, tuple[datetime, int]]:
    """``{team: (cut-off, week)}`` for each team's latest finished game, from
    the cached schedule; {} without one.

    An availability flag is about one game, the team's next one when the note
    was written. The weekly rollover (`week_start`) only retires it on Tuesday
    morning, and the current week (`current_week`) turns over hours before
    that, when the Monday game ends -- and for a Thursday or Sunday team the
    game is over days earlier. Monday of week 16 2026, planning the week-17
    final: "Evans (Achilles) has been ruled out for Sunday's game at Kansas
    City", written on Friday, still capped his P(plays) at 0 the day after
    that game, and the briefing said to swap him out. The cut-off is
    ``GAME_NEWS_SPAN`` after the kickoff, so the notes written during the game
    go with it.
    """
    if db is None or not hasattr(db, "get_week_kickoffs"):
        return {}
    now = now or datetime.now(UTC)
    try:
        from .game_clock import GAME_LENGTH, parse_kickoff
        from .teams import normalize_team
        from .week_context import infer_from_schedule
        got = infer_from_schedule(db, now)
        if not got:
            return {}
        season, week = int(got[0]), int(got[1])
        out: dict[str, tuple[datetime, int]] = {}
        for wk in range(week, max(0, week - 1 - _PLAYED_LOOKBACK_WEEKS), -1):
            for team, kickoff in (db.get_week_kickoffs(season, wk) or {}).items():
                code, when = normalize_team(team), parse_kickoff(kickoff)
                if not code or when is None or code in out or when + GAME_LENGTH > now:
                    continue  # unknown, a later game already found, or not over yet
                out[code] = (when + GAME_NEWS_SPAN, wk)
        return out
    except Exception as e:
        logger.debug(f"played games unavailable: {e}")
        return {}


def for_week(flags: list[dict] | None, week: int | None, current: int | None) -> list[dict]:
    """``flags`` as they bear on the game of ``week``: for a later week than
    the current one the game flags (`GAME_FLAGS`: "ruled out", "limited on
    Wednesday") are about a game before it and are left out."""
    flags = list(flags or [])
    if week and current and week > current:
        return [f for f in flags if f.get("flag") not in GAME_FLAGS]
    return flags


def build_index(rows: list[dict] | None, now: datetime | None = None,
                extra: list[dict] | None = None,
                news: list[dict] | None = None,
                week: int | None = None,
                played: dict[str, tuple[datetime, int]] | None = None,
                ) -> dict[tuple[str, str], list[dict]]:
    """``{(normalized name, team): [signal]}`` from stored report rows.

    `rows` are ``player_injuries`` rows (``player_name``, ``team_id``,
    ``injury_description``, ``date_reported``, ``sources``); `extra` takes
    the same shape for any other text (``text`` instead of
    ``injury_description``), e.g. items from ``get_nfl_news``; `news` the
    stored news items (:func:`news_rows` / :func:`recent_news`), read first
    so a note both carry keeps the news item's link. Each signal: ``{flag,
    weight, snippet, date_reported, source, url, from_player}``.

    `week` is the current NFL week (:func:`current_week`). With it a flag
    whose phrase names a week is held against it: an availability flag has
    to name this week ("was ruled out for Week 14", read in week 16, is
    history; "won't play in Week 16", written on Sunday of week 15, counts
    although it predates the rollover), and so has a start ("expected to
    start in Week 15"); any other role flag may not be about a game two or
    more weeks back.

    `played` (:func:`played_games`) says when each team's latest game was
    over: an availability flag reported before that is about that game, not
    the next one, unless its phrase names a later week.
    """
    from .teams import normalize_team
    now = now or datetime.now(UTC)
    rollover = week_start(now)
    items = []
    seen_text: set[tuple[str, str, str]] = set()
    # Every listed player's last name, for attribution -- not only the ones
    # with a fresh blurb: a teammate's blurb can name a player whose own is old.
    by_team: dict[str, dict[str, str | None]] = {}
    for r in [*(news or []), *(rows or []), *(extra or [])]:
        text = r.get("injury_description") or r.get("text")
        name = r.get("player_name") or r.get("name")
        team = normalize_team(r.get("team_id") or r.get("team")) or ""
        if not name:
            continue
        last, key = _last_name(name), _norm(name)
        if last:
            names = by_team.setdefault(team, {})
            names[last] = key if names.get(last, key) == key else None
            names[" ".join(str(name).lower().split()[:2])] = key
        if not text:
            continue
        weight = recency_weight(r.get("date_reported"), now)
        if weight <= 0:
            continue
        dup = (key, team, text_key(text))
        if dup in seen_text:  # the same note from another source
            continue
        seen_text.add(dup)
        items.append((name, team, text, weight, r))
    index: dict[tuple[str, str], list[dict]] = {}
    for name, team, text, weight, r in items:
        owner = _norm(name)
        when = _parse_date(r.get("date_reported"))
        last_week = when is not None and when < rollover
        for hit in classify(text, owner, by_team.get(team), _last_name(name)):
            named = hit.get("week") if week else None
            if named and (hit["flag"] in GAME_FLAGS or hit.get("one_game")):
                if named != week:
                    continue  # about another week's game
            elif hit["flag"] in GAME_FLAGS and last_week:
                continue  # about last week's game
            elif named and week and named < week - 1:
                continue  # a role two or more games ago
            over = (played or {}).get(team) if hit["flag"] in AVAILABILITY_FLAGS else None
            if over and when is not None and when < over[0] and not (named and named > over[1]):
                continue  # about a game his team has played since
            conditional = bool(hit.get("conditional"))
            if conditional and hit["flag"] not in CONDITIONAL_KEEP:
                continue  # "if he's not cleared to play"
            source = r.get("source") or r.get("sources") or "injury_report"
            index.setdefault((hit["about"], team), []).append({
                "flag": hit["flag"],
                "weight": round(weight * CONDITIONAL_WEIGHT, 3) if conditional else weight,
                "snippet": hit["snippet"],
                **({"conditional": True} if conditional else {}),
                **({"activated": True} if hit.get("activated") else {}),
                "date_reported": r.get("date_reported"),
                "source": source if isinstance(source, str) else str(source),
                **({"url": r["url"]} if r.get("url") else {}),
                **({"from_player": name} if hit["about"] != owner else {}),
                **{k: hit[k] for k in ABSENCE_FIELDS if k in hit},
            })
    return index


def signals_for(index: dict | None, name: str | None, team: str | None) -> list[dict]:
    """The flags for one player, strongest (most recent) first, one per flag.

    Of the availability flags only the most recent one is kept: a later
    "expected to play" settles an earlier "unlikely to play" (and vice versa).
    """
    from .teams import normalize_team
    if not index or not name:
        return []
    found = index.get((_norm(name), normalize_team(team) or (team or "").upper())) or []
    best: dict[str, dict] = {}
    for s in sorted(found, key=lambda s: -s["weight"]):
        best.setdefault(s["flag"], s)
    # An activation is kept over a later mention of the window ("after
    # opening his 21-day window ...") -- `reserve_lifted` reads it.
    kept = best.get("designated_to_return")
    if kept is not None and not kept.get("activated"):
        activated = [s for s in found if s["flag"] == "designated_to_return" and s.get("activated")]
        if activated:
            best["designated_to_return"] = max(activated, key=lambda s: s["weight"])
    availability = [f for f in best.values() if f["flag"] in AVAILABILITY_FLAGS]
    if len(availability) > 1:
        newest = max(availability, key=lambda f: (
            _parse_date(f.get("date_reported")) or datetime.min.replace(tzinfo=UTC),
            f["weight"]))
        best = {k: v for k, v in best.items() if k not in AVAILABILITY_FLAGS or v is newest}
    return list(best.values())


def adjustment(flags: list[dict] | None, role_trend: str | None = None,
               availability: str | None = None) -> dict:
    """``{model_mult, confidence_delta, applied}``: what the flags change.

    Weighted by recency (a flag at weight w moves ``w`` of its effect),
    bounded (``MIN_MODEL_MULT``, ``±MAX_CONFIDENCE_SWING``). A lost role
    already found by `role_shift` keeps ``ROLE_LOSS_FLAGS`` to confidence;
    availability flags are ignored for a player already Out.
    """
    mult, conf, applied = 1.0, 0.0, []
    for f in flags or []:
        effect = EFFECTS.get(f["flag"])
        if not effect:
            continue
        if f["flag"] in AVAILABILITY_FLAGS and availability == "out":
            continue
        w = float(f.get("weight") or 0.0)
        m = float(effect["model_mult"])
        if f["flag"] in ROLE_LOSS_FLAGS and role_trend == "role_down":
            m = 1.0
        mult *= 1.0 - (1.0 - m) * w
        conf += effect["confidence"] * w
        if m != 1.0 or effect["confidence"]:
            applied.append(f["flag"])
    return {"model_mult": round(max(MIN_MODEL_MULT, min(1.0, mult)), 3),
            "confidence_delta": round(max(-MAX_CONFIDENCE_SWING,
                                          min(MAX_CONFIDENCE_SWING, conf))),
            "applied": applied}


def player_news(db, name: str, team: str | None, now: datetime | None = None) -> list[dict]:
    """The news flags for one player from the stored reports and news items
    (his own and teammates' that name him). Never raises; [] without a
    database."""
    from .teams import normalize_team
    if db is None or not name:
        return []
    try:
        rows = db.get_all_current_injuries() or []
    except Exception as e:
        logger.debug(f"news signals unavailable: {e}")
        return []
    canon = normalize_team(team) or ""
    rows = [r for r in rows if (normalize_team(r.get("team_id")) or "") == canon]
    news = recent_news(db, now, teams=[canon])
    return signals_for(build_index(rows, now, news=news, week=current_week(db, now),
                                   played=played_games(db, now)),
                       name, canon)


def role_security(proj: dict | None) -> dict:
    """``{score, label, reasons}``: how safe a player's role is, from a
    projection row -- its role read (``role_trend``), news flags
    (``news_flags``) and whether his volume is borrowed from a teammate who
    is out (``breakdown.vacated_volume``) or back / due back
    (``breakdown.returning_teammates``). ``score`` is in
    ``±SECURITY_RANGE``; label rising / secure / neutral / shaky / shrinking.
    """
    proj = proj or {}
    bd = proj.get("breakdown") or {}
    score, reasons = 0.0, []
    trend = proj.get("role_trend")
    if trend in ROLE_TREND_POINTS:
        score += ROLE_TREND_POINTS[trend]
        detail = "; ".join(proj.get("role_flags") or [])
        reasons.append(f"{trend.replace('_', ' ')}" + (f" ({detail})" if detail else ""))
    for f in proj.get("news_flags") or []:
        pts = SECURITY_POINTS.get(f.get("flag"))
        if pts:
            w = float(f.get("weight") or 0.0)
            score += pts * w
            reasons.append(f"news: {f['flag'].replace('_', ' ')} — \"{f.get('snippet', '')[:90]}\"")
    if bd.get("vacated_volume"):
        score += BORROWED_POINTS
        who = ", ".join(bd.get("starters_out_ahead") or []) or "a teammate"
        reasons.append(f"volume borrowed from {who} (out)")
    returning = bd.get("returning_teammates") or []
    if returning:
        score += BORROWED_POINTS
        reasons.append("trailing volume inflated while " + ", ".join(
            r.get("name", "?") for r in returning) + " missed games (back or due back)")
    score = round(max(-SECURITY_RANGE, min(SECURITY_RANGE, score)), 2)
    label = ("rising" if score >= 1 else "secure" if score > 0 else "neutral" if score == 0
             else "shaky" if score > -1 else "shrinking")
    return {"score": score, "label": label, "reasons": reasons}
