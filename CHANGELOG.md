# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Playoff bracket view.** `get_playoff_bracket` returns `view` next to
  Sleeper's raw list: rounds with their fantasy week, each game's teams by
  name and seed (or "winner of match 2 (LiztoWin vs HoustonRoughneck)"),
  winners and losers once decided, and with the new `my_roster_id`
  `my_status` (bye / alive / eliminated / champion / out) and `my_next`
  {round, week, opponent | opponent_from}. Seeds follow wins, then points
  for.
- **`get_playoff_odds` after the regular season.** Once no regular-season
  week is left it returns the final seeds (`regular_season_complete`,
  `seed`, `points_for`) with the bracket view instead of "can't be computed
  yet". When every NFL game of the current week is final but Sleeper has not
  booked it, the week's scores are counted (`folded_week`): the Monday after
  week 14 2026 showed 9-4 and simulated the finished week again. New
  `weeks_remaining`; `games_remaining` stays the matchup count, and the
  message says both.

- **Statuses carried over from a game already played** (`status_carryover`):
  Sleeper's `injury_status` and the ESPN report's status are set for one game
  and are not cleared when it ends. From a team's kickoff until its next
  practice report is stored (at the latest 72 h before the next kickoff) an
  Out / Doubtful is now read for the NEXT game: the report's own forward read
  (`game_status`, ESPN's `fantasyStatus`) where it is milder and the return
  date does not rule the game out, else Questionable; Sleeper's Out / Doubtful
  defers to the report. Reserve lists and a report that says Out on both
  fields are untouched. Used by the briefing, waiver targets, ROS, the trade
  finder, usage trends, late risk and the teammate-absence pricing of the
  projections. Monday of week 10: Kenneth Walker ("expected to go next
  Sunday") and Brock Bowers ("day-to-day") were Out and 0.0 for week 11, and
  Emmett Johnson was priced as Walker's replacement. `resolve_injury` returns
  `carried_over {from, last_kickoff, note}`; the briefing lists them under
  `statuses_carried_over`.
- **`plan_roster_moves` → `costly_drops`** and `steps[].drop_cost`: for every
  step that drops a player, the best legal lineup from that week to the last
  fantasy week with him, without him, and without him but with the add —
  `{lineup_points_lost, add_gain, net, weeks, cheaper_drop}`. A net loss of
  10 lineup points or more is a warning that names the cheapest drop instead
  and says when the player is merely on bye. Lineup points, not raw totals: a
  second QB's 140 "ROS points" cost one bye week. D'Andre Swift was dropped on
  his bye for a kicker in week 10 and no check said a lead back was leaving.
- **`get_weekly_briefing` → `week_status` / `previous_week`**: once none of
  your players is still to kick off, the week is `decided` (`final`,
  `points`, `opponent_points`, `outcome`). Called without `week`, the
  briefing then answers for the NEXT week (`week_source: "rolled_over"`,
  the finished week under `previous_week`); with `week` it shows the lineup
  that played.
- **Calibration refit notice**: `get_projection_accuracy` → `calibration`
  carries `weeks_behind` and, from two completed weeks on, `refit_due` (also
  in `interpretation`). `task calibrate` runs the fit.

- **`get_weekly_briefing` → `add_now`**: free agents worth adding right now —
  `{moves: [{player, position, team, projected_points, gain, replaces, drop,
  deadline, deadline_local, deadline_reason, summary}], error?}`. Read from
  `get_waiver_targets` (no second ranking): only real upgrades (`verdict ==
  "upgrade"`, waiver strategy `add_now` outside FAAB) that are instant adds
  in time for kickoff, with a drop the waiver tool will make (or an open
  spot). `deadline` is the earliest kickoff among the add, the starter he
  replaces and the drop — a locked player can be neither benched nor dropped.
  Week 9: KC DEF (+2.0, free agent) for CIN, whose Madrid game locked at 15:30
  Vienna, was in the waiver list and nowhere in the briefing. Runs alongside
  the briefing under a 20 s budget and never raises (empty block + `error`).
- **`get_waiver_targets` → `handcuffs`**: free agents trending up who back up
  one of your starters (same team and position; a WR on the same depth-chart
  spot) — `{player, position, team, behind, trending_adds, availability,
  waiver_timing, projected_points, reason}`, most-added first. Listed apart:
  the `targets` ranking is unchanged. The matching rule is now shared with
  `get_league_changes`' `trending_backup` items (`handcuff_tools.trending_backups`),
  which flagged Emmett Johnson behind Kenneth Walker III while the waiver list
  never named him. Each target also carries `replaces` (the starter he pushes
  out of your best lineup, null for an empty seat), and its `drop` its kickoff.

- **`plan_roster_moves`** (new tool, season/full profiles; 62 / 79 tools): checks
  a multi-step roster plan — `add`, `drop`, `claim`, `ir_move`, `activate`,
  `start`, `bench`, each with an optional `drop`, `when` ("now", "waivers",
  "after week 6", "week 7", "after the game", "Wed 09:00", ISO) and `slot` —
  before any of it is entered in Sleeper. Steps are replayed in time order (a
  claim takes effect at the waiver run) against the live roster and the
  league's rules: active-roster size when the claim processes (a claim without
  a drop on a full roster is invalid, quoting Sleeper's "too many players"
  rejection), IR slots and allowed statuses (`ir_audit`), an ineligible player
  in IR blocking every add, free agent vs on waivers and when a claim lands
  (`waiver_rules.waiver_status`), game locks (no drop / add / lineup move once
  his game started, until the week rolls over), byes and single-slot backups
  (QB/TE/K/DEF). Returns per-step valid / reason / fix (with a concrete drop
  candidate), the resulting roster, the best lineup per affected week before
  vs after (forced starts, locked starters kept), bye-crunch and empty-slot
  warnings for the next two weeks, `lost_backups` (only weeks the plan
  actually leaves uncovered), a checklist with deadlines ("enter the claim …
  before the waiver run (~Wed 09:00) — you are 10th of 10; rolling waivers")
  and what to verify afterwards. `suggest=True` (+ `goals` like "fill week-7
  FLEX hole", "DEF for bye", "TE backup") proposes a minimal move set from
  `get_waiver_targets` / `get_streaming_options`, keeping only pickups that
  raise that week's lineup by at least a point; needs more than two weeks out
  are listed as "later". `verify=True` diffs the plan against the current
  roster and processed transactions: done / partial / failed (Sleeper's note) /
  taken_by_other / pending_or_not_entered / not_happened.
- `get_transactions` lists failed claims apart (`failed_claims`,
  `failed_claims_count`) with Sleeper's `note` and a `reason_code`
  (roster_full, claimed_by_other, insufficient_budget, player_locked, other);
  `get_waiver_log`'s failed claims carry the same two fields.
- **Late-game risk planner** (`nfl_mcp/late_risk.py`): for every starter with an
  availability question (Q/D/Out, DNP practice, news "unlikely"/"game-time
  decision", list not out yet) his kickoff, expected inactives time, expected
  points, points if active and a P(plays) proxy (2023-25 practice backtest), the
  replacements that fit his slot (bench and instant-add free agents, directly or
  via a flex starter; the drop an add costs on a full roster) with their
  kickoffs, and keep / swap / wait options. The **decision deadline** is the
  earliest lock among the best replacements still unlocked: a Monday-night
  starter with only Sunday alternatives (Mike Evans, week 6) has to be decided
  before Sunday's 19:00 kickoff, while a Sunday-early starter with a later
  fallback waits for his own list. Times in Europe/Vienna. Surfaced as
  `late_game_risk` in `get_weekly_briefing` and `analyze_lineup`, and as the new
  tool `get_lineup_contingencies(league_id, roster_id, week)` (63 / 80 tools with `plan_roster_moves`).
- **Official inactives from ESPN's game-day roster** (core API
  `events/<id>/competitions/<id>/competitors/<team>/roster`, `didNotPlay`):
  the team's complete list, 404 until it is set. Week 5 checked: all 22
  "is inactive" gameday notes are on it. A team with it is in
  `official_complete_teams` and everyone else of theirs counts as active
  (projections, `my_starters`); `official_published_by_source` says which feed
  published which team. Matched to Sleeper by `espn_id`, else jersey + last
  name. The prefetch polls the lists every 3 min from T-100 min to kickoff
  (`NFL_MCP_PREFETCH_INACTIVES_POLL`, 0 = off), so a tool call finds them read;
  when a list was first seen is logged (the feed has no timestamp). Bounded
  like the other feeds (`partial` / `timed_out_sources` / `stale_sources`).
- **Late-game risk: rearrange step** (`get_lineup_contingencies`, briefing
  `late_game_risk`): when the at-risk starter's slot rules out the only fallback
  still unlocked at his inactives (Mike Evans in WR, Monday night; the one
  same-game option Rachaad White is a back), the planner tries a slot swap with
  an unlocked starter (Evans to FLEX, DeVonta Smith to WR). If that keeps a
  better fallback, "wait" is priced under the new seating
  (`options.wait.requires_rearrange`) and, when it is the recommendation, the
  swap is the first step (`rearrange`: moves, `act_by` = the earlier of the two
  kickoffs) and the first deadline: "move Mike Evans to FLEX and DeVonta Smith
  to WR before Sun 18.10. 19:00 -- keeps Rachaad White as the fallback at his
  inactives; then wait ...".
- **Snap risk** (`projections.snap_risk`, every weekly projection): a player
  whose team's latest game had him active with under 10% of the offensive
  snaps (after an earlier week with a real role; Sleeper weekly lines), or with
  a recent `limited_snaps` news flag, gets a lower floor (the band below the
  mean × `SNAP_RISK_FLOOR_WIDEN` 1.3; WR 0.68 → 0.88 of the mean), −5
  confidence and, after the zero-snap game only, a 7% mean cut
  (`SNAP_RISK_MEAN_MULT`; news alone is already priced on our share). Reported
  as `snap_risk` and `breakdown.active_no_snaps`; `compare_players_for_slot`
  puts it first in the reasoning and names it in the verdict when the winner
  carries it and the runner-up does not. Heuristic and deliberately
  conservative (no flagged backtest sample yet); the calibrated `_VOLATILITY`
  widths are unchanged for everyone else. Ladd McConkey, week 6: 8.7 / floor
  2.8 → 8.1 / floor 0.9.
- **Weekly calibration** (`nfl_mcp/calibration.py`, fit by
  `python -m evals.backtest.weekly_calibration --db nfl_data.db [--write]`):
  the first calibration from the 2026 graded weeks. One shrunk multiplier per
  position × tier (rank in Sleeper's week in the league's scoring: top 12 / 24,
  next 12 / 24, rest) on the blended weekly projection and on every later ROS
  week's blend and streaming K/DEF week. Fit on Sleeper's projections priced in
  both leagues' scoring against the real stat lines (4,107 player-weeks, weeks
  1-7), shrunk `1 + (ratio − 1)·n/(n + 200)`, capped 0.85-1.10, a cell kept only
  with n ≥ 60 and a lower held-out MAE (fit weeks 1-5, graded 6-7), then refit
  on all weeks. Kept: RB T2 0.94 / T3 0.975, WR T2 0.958, TE T2 0.972, QB T2
  0.997, K T1 1.027, DEF T1 0.956 / T2 0.993; no top-tier skill cell passed
  (the "stars under-projected" pattern was not in the data). Held out: all
  players MAE 4.47 → 4.45, bias +0.22 → +0.08; the two leagues' served
  projections MAE 5.51 → 5.47, bias +0.90 → +0.76. The multiplier is in
  `breakdown.calibration_mult` / `calibration_tier` and the projection log's
  signals (the next fit divides it back out); `get_projection_accuracy`
  reports the active table under `calibration`.
- **DEF event calibration**: Sleeper's DEF line has its scoring-event counts
  scaled before pricing (`def_components`: defensive TDs ×0.72 — 2026 came in
  at 0.47 of the projected rate —, fumble recoveries ×0.93, sacks ×0.96, …).
  Points allowed were already right (projected vs real by band, and the tier
  pricing incl. the negative 28-34 / 35+ tiers matched the real tier points),
  so the top-12 defenses' ~14% over-projection came from big plays. Held-out
  DEF MAE 4.27 → 4.19 (served DEF rows 4.63 → 4.49).
- `get_trade_market` / `analyze_trade` counters: **manager activity** factor in
  `acceptance_likelihood` (`W_ACTIVITY` 0.4, hand-set): completed transactions
  over the last three legs (none −0.5, 1-2 0, 3+ +0.5) minus 0.5 per empty /
  IR / bye starter left in last week's lineup (at most two), clamped −1..+0.5;
  `manager_activity` on each team profile.

### Changed

- **`get_rosters` and `get_matchups` return a compact view by default.** Each
  player is `{player_id, name, position, team}` (matchups: plus `points`),
  starters come in slot order, and a defense has its name and team. A whole
  league is now 16,000 to 21,000 characters; the previous 300,000 to 370,000
  were more than an MCP client takes in one result. The new `roster_id`
  parameter narrows the answer to one roster, or to one matchup including the
  opponent's side, and `detail="full"` returns the previous shape with the
  per-player enrichment. Internal callers are unchanged.
- **`late_game_risk.at_risk[].waiver_claims`** lists players on waivers whose
  claim processes before both kickoffs, each with `claim_processes_at` and
  `unlocked_at_his_inactives`. A player qualifies when he would beat every
  bench player and every instant add for the slot, or when he is still
  unlocked at the starter's inactives and beats the fallback the plan has.
  Early in the week nearly every unrostered player is locked on waivers, so
  the plan used to name no free agent at all.
- **The late-game plan weighs those claims.** Each row carries
  `expected_points`, which is what the plan is worth if the claim goes
  through, and `gain`, which is what that adds to the recommendation without
  the claim. `role` says how the claimed player is used: as the fallback once
  the starter's inactives are out, or as the starter when he locks before
  that or projects above the starter's points if active. On a full roster the
  row names the `drop`, and a claim for which nobody can be dropped has no
  gain. A claim cannot wait for the inactives and can go to a manager ahead in
  the waiver order, so it does not change the keep / swap / wait
  recommendation. When the best claim adds 0.5 points or more, it is the
  first step of the plan: `options.claim` and `claim` describe it,
  `claim.otherwise` is the recommendation in case the claim loses, the
  summary starts with the claim, and `decision_deadline` is the time by which
  it has to be entered. Two starters at risk never count on the same claim.
- **`get_waiver_targets` has the verdict `cover`.** A starter with an
  availability question raises a second waiver question besides the lineup
  gain, namely who takes his slot if he is ruled out. The tool now asks the
  late-game planner with the pool it has already projected and lists every
  claim that the plan prices at 0.5 expected points or more. Such a target
  carries `covers` with the starter, his P(plays), the `role`, the plan's
  `expected_points` and the `gain`. It is ranked by lineup gain plus cover
  gain. Its worth is "medium" at a cover gain of 0.5 or more and "high" at
  3.0 or more (`waiver_rules.horizon_worth`, `driven_by: "cover"`), so
  `claims_worth_making` includes it when the waiver strategy says to claim.
  In the last two weeks of the season the cover gain also counts when the
  drop is paired. The message names the starters that are covered.

### Fixed

- **An opponent's injury is no longer charged to the player a note is about.**
  "with CB Quinyon Mitchell (quad) ruled out and DT Jalen Carter (neck) deemed
  doubtful" closed a note about Keenan Allen and put his chance to play at 0 in
  week 17. A phrase right after a full name that is neither his nor a known
  teammate's, introduced by a position or followed by an injury in parentheses,
  is now dropped. Of 24,185 stored notes eleven flags went away, all of them
  wrong; precision and recall on the labelled notes did not change.
- **Week 17 follow-ups: designations from a game in progress, cover claims.**
  - A "Questionable" that Sleeper set during a game no longer outlives the
    player's return to that game. The news classifier has two flags for notes
    from a game in progress, `returned_to_game` and `left_game`. From a
    team's kickoff until the first practice report of its next game, Sleeper's
    Questionable or Doubtful is cleared when a return note from that game is on
    file and no later note reports a new doubt, an exit or a ruling
    (`news_signals.returned_in_game`; `designations_cleared` in the briefing
    gives the basis `returned_in_game`). Woody Marks hurt an ankle before
    halftime on Thursday of week 16 and came back for the second half. Four
    days later he was still priced as questionable for week 17. An Out that is
    carried over as an open question is not affected, and a designation in the
    team's own report still counts.
  - `get_waiver_targets` did not list the claim that the briefing's late-game
    plan recommended. In the week-17 final the plan for Mike Evans
    (questionable) named Harrison Wallace III as the fallback to claim, and the
    waiver list for the same roster left him out because he beat nobody who
    was starting. Both tools now read the same plan (see `cover` under
    Changed).
  - The briefing, the waiver targets and the trade finder lost the status
    windows of an injury index that had no report rows (`injury_index or {}`
    on an empty index). They now keep the index.

- **Week 17 review: stale availability news, usage, waiver timing.**
  - An availability flag from the news ends with the game it was written for.
    `news_signals.played_games` reads from the schedule when each team last
    finished a game. A "ruled out", "expected to play", "unlikely to play" or
    "game-time decision" reported before that is dropped unless the note names
    a later week. Such a flag used to stay in place until the weekly rollover
    on Tuesday morning. On the Monday of week 16 Mike Evans, who had been
    ruled out on Friday for Sunday's game, was still at P(plays) 0 for the
    week-17 final, and the briefing said to swap him out.
  - `late_risk.attach_news` takes the week being planned and leaves the game
    flags out for a later week, as the projections do
    (`news_signals.for_week`). It used to fill them back in for every row that
    came without flags.
  - Usage stats (`refresh_data` scope `usage`, also in the prefetch) are now
    stored for the current week as soon as a team's game is over. They used to
    be stored once the week had turned over, so a look at next week on Sunday
    night or Monday read usage that was a week old, and Stefon Diggs was
    "trending up" after a one-target game. Rows from a game still in progress
    and rows of players without a known team are left for a later run. The
    cached team target totals are dropped after a write.
  - Waiver timing now follows the moves both leagues processed this season
    (`waiver_rules`). A dropped player clears `waiver_clear_days` days less an
    hour after the drop (47 h in 11 of 11 cases, 23 h with one clear day). The
    old rule, midnight Pacific on a calendar day, was up to 23 hours early.
    Under daily waivers every add on the day before a run is a claim that
    processes in that run, and the daily league accordingly made no free-agent
    add from Tuesday to Friday all season. `waiver_status` reports such a
    player as on waivers, with `claim_processes_at` the next run and
    `clears_at` the last run of the week, after which adds are instant again.
    `next_run` knows the run days (`daily_waivers_days`); without daily
    waivers the next run is the one on the waiver day. `get_handcuff_map`
    reports `claim_processes_at_local` next to `clears_at_local`.
  - `priority_strategy` no longer tells a manager whose claim costs no places
    in the waiver order to wait for free agency when the player is of low
    worth.

- **Week 16 review: lineup decisions.**
  - The late-game planner no longer overprices waiting. The fallback's share
    now comes from the same discount as the starter's projection, so waiting
    cannot be worth more than the better of the two outcomes.
  - Two at-risk starters are never given the same replacement or the same drop.
  - New `late_game_risk.start_first`: an at-risk bench player who kicks off
    before the starter preferred to him is started until his inactives are out.
    The affected rows in `recommended_lineup` and `changes` carry
    `late_decision`. Example: Joe Burrow (questionable, Saturday) and Cam Ward
    (Sunday), 19.6 expected points instead of 16.3.
  - `analyze_lineup` prices the opponent with his injuries, as the briefing does.
  - Start/sit answers say when a player is questionable, how often such players
    suit up, and which role or quarterback discount is in the projection.
- **Week 16 review: later weeks.** A question about week 17 asked during week 16
  no longer applies this week's designations and availability news. Out players
  stay out unless their return date falls before that game; reserve lists are
  unchanged. `project_players` and start/sit now read statuses left over from
  a finished game the way the briefing does.
- **Week 16 review: waivers.**
  - New `next_week_stashes` in `get_waiver_targets` and in the briefing's
    `add_now`: free agents who improve next week's lineup, with the kickoff
    after which they go on waivers.
  - With two fantasy weeks or fewer left, drops are ranked by the points the remaining
    lineups lose; market value is ignored.
  - A move for a later week never drops a player this week's lineup needs.
  - The backup of a doubtful starter inherits his volume, as for one who is out.
- **Week 16 review: news flags.** Recaps, references to other weeks, absences
  that have ended and hopes are no longer read as this week's availability.
  "As lead back Jahmyr Gibbs was ruled out for Week 14" had marked him as ruled
  out for week 16.
- **Week 16 review: playoffs.** `get_playoff_odds` reports the consolation or
  toilet-bowl game of a team outside the winners bracket. The losers bracket
  names each game's winner, who advances and the league places at stake. Settled
  playoff odds no longer drive the automatic risk mode.
- **Week 16 review: other tools.** `get_handcuff_map` shows who is on waivers and
  skips injured backups. `get_opportunity_projections` prefers exact names and
  lists `unmatched` queries. `get_usage_trends` includes the current week once
  its Sunday games are logged. `get_trade_market` lists no partners after the
  deadline. Injury changes carry the report text of their own date. Waiver rules
  name the weekdays of daily runs. `get_trending_players` omits the raw JSON.
- **`get_player_ownership(roster_id=...)`: can this roster take an add now?**
  New `your_roster` {open_spots, droppable_now, locked, can_add_now,
  unlocks_at_local?, note}; with no open spot and every rostered player's
  game started, each unrostered player carries `add_blocked` -- an "instant
  add" that has to wait for the week to roll over.
- **Waiver drops across positions without a market value use the lineup.**
  When the add and the drop play different positions and one has no market
  value, the comparison is the rest-of-season points the best lineup gains
  by the swap, week by week (ROS weekly points), not raw ROS totals.
- **Saturday designations are read from the news, not from Sleeper's
  `news_updated`.** A new `designated` news flag ("added to the injury
  report", "is listed as questionable") dated on a later ET day than the
  final report keeps the designation; any other Sleeper update no longer
  does (#303's heuristic kept leftovers that Sleeper had touched for another
  reason). The labelled-news eval leaves the new flag unscored
  (`UNSCORED_FLAGS`; 20 hits on the set, all correct, hand-checked).

- **A designation added after the final report is not cleared by it.** A
  Sleeper Questionable / Doubtful whose `news_updated` falls on a later US
  Eastern day than the team's final practice report (a Saturday addition)
  is kept instead of being read as a leftover (`designation_cleared_by`,
  `resolve_injury`, the briefing's `designations_cleared`): Pat Freiermuth,
  week 10 2026, added Saturday (illness, Q) for the Sunday-night game, was
  priced healthy and missing from the late-game risk. Errs toward keeping a
  designation when Sleeper updated the player for another reason.

- **Matchup tiers as text.** "elite" names the defense (top 5 against the
  position); a ROS reason "elite matchup" read as a good thing for the player
  (Mike Evans vs KC). Text now uses `matchup_tools.tier_label` ("very tough
  matchup", "tough matchup", ..., "smash matchup"): ROS weekly reasons,
  the matchup message, and a new `matchup_label` next to `matchup_tier` in
  `analyze_lineup`. The tier values are unchanged.
- **`get_streaming_options`: K / DEF ranked and cut by projected points.**
  The list was sorted by `stream_score` (matchup softness) before `top_n`,
  so the best-projected free defense could fall outside it (MIN, week 12
  2026). Other positions keep the matchup score.
- **`get_bye_week_plan`: a player whose game is over holds his slot.** A
  Thursday defense (ROS 0.0, "already played") was read as not playing and
  reported as a DEF hole for the week; he now fills it (`already_played` on
  the lineup row) and the week's total counts what is left to play.
- **Inactives: carried-over roster flags are not listed as inactives.**
  ESPN game-roster flags the previous game also carried, with nothing
  backing them, moved from `inactives` (as `official: false`) to a new
  `unconfirmed_flags` list; `my_starters` has a `likely_active` bucket for a
  starter whose only mark is such a flag on a team whose list is out (Tee
  Higgins, week 14 2026: on the at-risk list next to a complete CIN list
  that did not name him; he played). `at_risk` keeps the row's own `basis`.
- **Inactives: ESPN's seeded game roster is not a published list.** A game
  roster with no inactive at all, or whose every flag is the previous game's
  and unbacked, stays pending: before, it made the team "complete" and
  everyone on it "confirmed active" (Brock Bowers, week 11 2026, minutes
  before he was ruled inactive).
- **Lineup reasoning: a rest DNP week is not a practice warning.** With a
  `practice_note` (no injury, no designation on the final report) the week
  scores as a full one and reads "rest ... expected to play" instead of
  "⚠️ Did not practice" (Stefon Diggs, weeks 11–14 2026).
- **Waiver drops: the backup of an at-risk starter is kept.** A bench
  player with the same team and position as a starter who is questionable /
  doubtful / out or did not practise last is not offered as the drop
  (`_at_risk_handcuffs`). Week 14 2026, Friday: Kyle Monangai was paired with
  dropping Sione Vaki while Jahmyr Gibbs had two DNPs; Gibbs sat, Vaki
  started.
- **Waiver drops: no raw ROS comparison across positions.** When the add and
  the drop play different positions and both have a market value, the value
  decides (it prices the position and the league's QB format); a speculative
  QB2 at 135 ROS no longer costs a 55-ROS RB the lineup uses.
- **Waiver drops: a drop that is only locked is named.** When the drop
  would be a player whose game has started, `drop_note` says to drop him once
  his game is over instead of "nobody on your bench is worth less" (`add_now`
  already skips such a move).

- **`analyze_lineup`: a swap is measured against keeping the late-swap
  option.** Benching an at-risk starter (questionable, news) for a player
  whose game locks before the starter's inactives used to count only the
  projections. Kept, the starter is worth `P(plays) x if-active points +
  (1 - P(plays)) x` the best bench player still unlocked after his inactives
  (`late_risk`); the swap's `gain` is now taken against that, so a hedge-
  destroying swap inside the noise lands in `marginal_changes`. The change
  carries `late_swap_hedge {keep, play_probability, if_active_points,
  fallback, fallback_points, decided_at, kept_value, projection_gain}`. Week
  14 2026, Sunday 18:00: "Vaki (13:00 ET) for Evans (Q, 16:25 ET), +3.0"
  ignored Warren (Monday) as the replacement for an inactive Evans.
- **News: practice-rep management is not a game snap count.** A
  `limited_snaps` hit that names reps or a workload (not snaps / a pitch
  count) in a sentence about practice or a practice day is dropped: "could
  have his reps managed Thursday and/or Friday" gave Joe Burrow a 0.9
  snap-risk flag and a 6.4 floor in week 14 2026. Snap counts on game day
  ("Thursday night's game" included) still flag.
- **News: a bigger share is not a committee.** A `committee` hit in a
  sentence about more touches / carries / usage for him ("dictating the
  rotation", "the potential usage increase") is dropped (Omarion Hampton,
  week 10 2026).
- **ROS: a return date on the next game day no longer costs that game.**
  `_weeks_from_return_date` counted days from today, and `expected_absence`
  made every Out miss at least one game, so a Monday report with ESPN's return
  date on next Sunday priced the game he is back for at 0.0 (Jahmyr Gibbs and
  D'Andre Swift, week 15 2026). Games are now counted from the weekend's
  Sunday, a game on the return date is played, and where the schedule cache
  has the team's kickoff the US Eastern game day decides per week (a
  Monday-night return game counts as played).
- **ROS: Doubtful with a multi-week reading is priced like Out.** A Doubtful
  player whose news or report says "week-to-week" / "multiple weeks" (or a
  recent `week_to_week` news flag, or a stated length) now misses those games
  in ROS; before he had full points from next week (A.J. Brown, week 12
  2026). An Out with a recent `week_to_week` flag counts two games.

- **`get_streaming_options` listed a rostered Washington defense as a free
  agent**: availability tested the row's canonical team code (`WSH`) against
  the league's rostered Sleeper ids, and Sleeper keys that one defense `WAS`.
  `only_available=True` (also used by `plan_roster_moves`' streamer
  suggestions) therefore kept it. The unit is now looked up by
  `teams.sleeper_defense_id`, and `availability.unit_player_id` is that id.
  Week 11 2026: WSH was offered as the week-12 streamer in a league where
  another team held it.
- **Briefing of a finished week**: with every starter locked and nobody left
  to choose from, `get_win_probability_lineup` refused the call ("your_players
  is required") and the briefing came back with no lineup, no win probability
  and all ten starters under `move_to_bench` (Ropeway, Monday of week 10,
  152.06 : 99.96). A fully locked roster is now a lineup.
- **Weekly calibration fit counted the week still being played**
  (`evals/backtest/weekly_calibration.py`): every projected player of a team
  yet to play was graded as a 0. Weeks count once their last kickoff is six
  hours behind. Table refit on weeks 1-9 (was 1-7); no QB top-12 cell — the
  under-projection on the leagues' own QB rows (−2.2, n=74) is not there on
  the league-wide population (+2.2 on the held-out weeks).
- **Signal review, news flags**: `current` was the mean logged news multiplier
  of a flag's rows, i.e. the other flags they also carry, so
  `expected_to_play` (weight 1.0) read "multiplier 0.934 looks too low". A
  flag now reports its own `EFFECTS` weight, and none when it has no
  multiplier (37 of its 50 rows had no designation at all; the 11
  Questionable ones were on target, 97.6 projected vs 96.4).
- **Briefing `add_now` timed out under load.** The waiver read ran under a
  fixed 20 s from the start of the briefing; on 2026-11-09, with two
  briefings in flight, it returned "waiver targets not read within 20s"
  (the read alone takes ~12 s on an idle server). The briefing now starts
  the read first and collects it last (`add_now.start` / `collect`): the
  read gets the briefing's own duration for free, then a 15 s grace; an
  uncollected read stops after 90 s. `build_block` (start + collect within
  one budget) remains for callers with nothing of their own to overlap.
- `get_waiver_targets` → `teamless_on_roster` marked no player as
  `in_reserve` (the roster's reserve list was not passed), so a released
  player parked in an IR slot was offered as the drop for a claim.
- **A final practice report that repeats the day before's statuses was never
  stored.** The NFL.com page carries no date, so a snapshot identical to the
  latest stored day is taken for that day's report still up and skipped —
  compared on the practice statuses alone. The Cardinals', Texans' and
  Chiefs' Friday reports of week 9 repeated Thursday's statuses and added
  six, two and four game designations (David Montgomery: Out); none was
  recorded, and the three teams had no final report all weekend. The
  comparison now includes the designation (`practice_reports.report_key`,
  `get_team_practice_snapshots`).
- **An early ruling read as the final report.** `get_team_final_report`
  took the latest day with any game designation for the final report; the
  Patriots ruled three players out on Wednesday of week 10, and from
  Thursday every Sleeper "Questionable" on the team was `designation_cleared`
  (priced healthy) — the briefing, `get_lineup_contingencies` and the
  projections all read it. The final report is now the week's last report
  day — Friday for a Sunday game, Saturday for Monday, Wednesday for
  Thursday — from the rows' own game date (else the cached schedule), and a
  news note dated that day is not the report; with neither a game date nor a
  schedule, only a Friday or Saturday carrying a designation counts.
- `test_news_saying_no_designation` read the clock and failed from
  2026-11-11 (a fixed note date aged past the four-day window).

- **Released players on your roster are flagged.** A player his NFL team cuts
  has no game, so the projection tools skipped him and he vanished from every
  list but `not_projected` (Kendre Miller, released by the Saints on
  2026-11-07, sat on a VLBG bench unflagged through Monday). New
  `nfl_mcp/teamless.py`: the briefing and `get_waiver_targets` list
  `teamless_on_roster` (drop now: never locked); he leads
  `drop_candidates` and is the drop a claim pairs first (so `add_now` uses
  him too); `get_league_changes` reports `kind: "teamless"` (90 starter / 75
  bench) on every check until he is dropped.

- **Game-day availability (week 9 2026 findings).**
  - The briefing's `late_game_risk` saw no practice week for a starter
    without a designation (the report sat on the input, not on its injury),
    so it called Stefon Diggs (DNP-DNP-DNP) safe while
    `get_lineup_contingencies` flagged him. `late_risk.from_projection` now
    reads the input's own report.
  - `get_lineup_contingencies` / `analyze_lineup` kept a confirmed-active
    starter "at risk" after his team's game roster was published:
    `PlayerAnalysis` dropped the gameday decision. It now carries
    `gameday_status`.
  - The team's final practice report (the only day NFL.com fills game
    statuses; `db.get_team_final_report`, `practice_reports.final_designation`)
    settles designations: a Sleeper Questionable / Doubtful the final report
    no longer carries (or that fresh news calls "not on the final injury
    report" / "doesn't have a designation", `news_signals.designation_cleared`)
    is stale and priced as healthy (`injury_match.designation_cleared_by`;
    Michael Wilson was still Q on Saturday). The ESPN report's own
    designation is never overridden. The briefing lists them under
    `designations_cleared`.
  - A DNP week with no injury listed and no designation on the final report
    gets `practice_note` ("rest/personal: expected to play") in
    `practice_reports` / analyses, is no late-game risk, and plays with
    P 0.97 (heuristic) instead of 0.9.

- `get_league_changes` news is attributed to the player it is about, not to
  every roster player its text names. The subject comes from the feed's player
  field (CBS) or a "<Team>' <Player>:" / "<Player>:" title: "Ravens' Rashod
  Bateman: Another one-catch game in loss" is no longer Zay Flowers' news. A
  same-team teammate at a related spot (same position, WR/TE together) who
  will miss time (news_signals `ruled_out` / `unlikely_to_play` /
  `multi_week_absence` / `week_to_week`, or "listed as out", "not practicing",
  "doubtful", "suspended", IR, "sidelined") is kept as the new kind
  `teammate_news` at 0.75 of the news weight ("Tyler Allgeier: teammate Bam
  Knight ruled out (...)", `subject_player`) -- not for a player who misses
  the week himself (Out / IR / PUP / suspended / Doubtful by the injury report
  or Sleeper status, `misses_this_week`). General roundups (previews,
  picks, pickups, rankings, start/sit) are left out. A news item's importance
  follows its `signal` (absence 1.25x, role / availability / transaction 1x,
  stat line 0.6x, none 0.15x; a name only in a general article's body half):
  "Joe Burrow makes time for art in Madrid" drops from 40 to 6. New fields on
  news items: `relation` (self / mention / teammate), `signal`, `flags`.
- News classifier: a reporter's impression ("said he got the sense that
  DeVonta Smith (hamstring) will not play", "doesn't sound like he'll play",
  "I'd be surprised if he plays", "believes he won't play") is
  `unlikely_to_play` (P(plays) capped at 0.25) instead of `ruled_out` (0);
  "surprised if he didn't play" flags nothing. 12 labelled sentences added;
  held-out precision / recall unchanged (1.00/0.56, 1.00/0.71, 0.94/0.55),
  dev 0.97/0.93 → 0.97/0.94.
- `get_weekly_briefing` `bench` is the whole bench of the recommended lineup
  (every active-roster player outside it, highest projection first); it used to
  hold only the set starters the recommendation sits (VLBG showed
  `["Jordan Love"]` with Mahomes and Andrews also benched). Those are now
  `move_to_bench`.

- **`get_player_ownership`**: once a team's game this week has started, an unrostered
  player also gets `in_time_for_next_kickoff` / `next_kickoff_local` — a claim
  processing on waiver day still helps next week (`in_time_for_kickoff` was False
  for NYJ DEF on the Monday after week 6).
- **Team defenses by name** (`get_player_ownership`, `plan_roster_moves`,
  `project_players`, start/sit and every lookup through
  `lineup_tools.name_candidates`): "NYJ", "KC" and "MIN" resolved to Nyjalik
  Kelly, KC Concepcion and Dominic Zvada (the athlete search is a substring
  match and a DEF row has no `full_name`), while "MIN DEF" and "Minnesota
  Vikings" came back unresolved. New `teams.team_defense_code` recognises an
  exact code or alias (JAC/JAX, LA/LAR, WAS/WSH), the same with
  `DEF`/`D/ST`/`DST`/`Defense`, and a full team name, nickname or single-team
  city; those resolve to the team's defense under Sleeper's id
  (`teams.sleeper_defense_id`, Washington = `WAS` — the planner used to return
  `WSH`, which is on no roster). Exact matches only, so player names that start
  with a code still resolve to the player, with the usual ambiguity warnings.
- **`plan_roster_moves` claim timing**: a claim on a player locked by this
  week's game processes at the rollover, but `in_time_for_kickoff` was compared
  with that (already started) game, so a Wednesday claim for a Sunday game got
  "The claim lands after NYJ's kickoff this week — he only helps from next
  week." It is now compared with the kickoff of the week the claim processes in.
- **`plan_roster_moves` drop "at waivers"**: `when: "waivers"` resolved to the
  next daily run, before the weekly rollover, so dropping a player whose game had
  started was reported locked ("cannot be dropped") though at the waiver run he
  is droppable. A drop at waivers of a locked player now happens at the rollover
  (like a claim on a locked player), and the checklist says so: "Drop KC after
  the week rolls over (~Wed 21 Oct 09:00)".
- **`get_lineup_contingencies` / `late_game_risk`**: when an availability news flag
  (`expected_to_play`, `unlikely_to_play`, `game_time_decision`, `ruled_out`) moves
  P(plays), the starter's keep value is now P(plays) × his if-active points instead
  of the projection, which prices only the designation and practice week. Mike
  Evans (Q, DNP ×3, "expected to play") showed 85 % next to 8.2 expected points
  (≈10.6 when consistent). New field `expected_points_basis`.
- **`get_lineup_contingencies` / `analyze_lineup`**: the late-game block now reads the
  availability news flags itself; `analyze_lineup` rows carry none, so the standalone
  tool showed Evans at 56 % while the briefing (projection rows) showed 85 %.
- **`get_gameday_inactives` / gameday projections**: ESPN seeds a game roster from
  the team's previous game, so before the new list settles last week's
  `didNotPlay` flags sit next to this week's. On 2026-10-18 at T-29 PHI's list
  showed DeVonta Smith, Jonathan Greenard, Marcus Epps and Drew Kendall (week 5's
  inactives, all active in week 6) as official inactives. A flag the previous game
  also had now counts only when the injury report has the player out this week
  (ESPN status or Sleeper `injury_status` Out/Doubtful/IR/…) or a gameday note has
  him inactive, and never against an "is active" note; flags new to this game
  count as before. When the previous game's roster cannot be read, every flag
  needs that backing. Unbacked flags are returned as `unconfirmed_inactives`
  (tool rows `official: false`, `basis: "espn_game_roster_unconfirmed"`) and stay
  out of the gameday active/inactive index. The previous game is found from the
  stored schedule (or the scoreboard), its flags cached per process.
- **`get_gameday_inactives`**: the same player no longer appears twice under two
  names ("Marquise Brown" from the roster, "Hollywood Brown" from the ESPN note):
  the injury list's athletes carry no `id`, so it is now read from the
  player-card links, and the inactive rows are deduplicated by Sleeper / ESPN id.
- **IR return ignored** (`project_players`, `get_weekly_briefing`, `audit_ir_slots`, ROS):
  a player whose team activated him from IR / PUP / NFI while Sleeper still lists the
  reserve status is now priced by the injury report's game designation and practice
  week (e.g. Q + LP), not as IR. The activation is read from the report text or the
  fresh news (`designated_to_return` hits now carry `activated` for a past-tense
  activation — not "will likely be activated" / "assuming he's activated";
  `news_signals.reserve_lifted`, 7 days, undone by a later placement); resolved
  injuries carry `reserve_lifted: true`. The IR audit no longer suggests `move_to_ir`
  for him (in the IR slot it says `activate`), and the reserve minimum stint no
  longer overrides an explicit activation (`ros.expected_absence`). A.J. Brown
  (activated Saturday, questionable, Sleeper "IR") projected 0, sat in `unavailable`
  and was suggested for IR with "at least 4 weeks". The sentence splitter no longer
  breaks after an initial ("A.J. Brown"), and "activated A.J. Brown (ankle) from
  injured reserve" now matches.
- **News: hypothetical availability** (`news_signals`): "in case X is ruled out",
  "should he (ultimately) be ruled out", "were he to be ruled out" are conditional
  and never yield a `ruled_out` / `unlikely_to_play` flag; `late_risk` also ignores
  any flag marked `conditional`. The NBC note "fantasy managers need a backup plan in
  case Freiermuth is ultimately ruled out" capped his P(plays) at 0.

## [0.10.0] - 2026-10-11

0.9.5 made the recommendations follow role and injury trends. This release
calibrates them against real outcomes, prices the whole rest of the season
Sleeper-first, reads far more news, and turns the server into a strategy tool:
risk-aware lineups, a league trade market, and a weekly check of which signals
actually worked.

14 PRs (#244, #255–#267). Highlights:

- **Rest of season, Sleeper-first:** later weeks blend 0.25 model + 0.75
  Sleeper per week; value trajectory compares a player's trailing rate with
  the next four blended weeks (catches backups about to lose their role).
- **Calibrated against nflverse 2023–25:** questionable + limited practice
  ≈0.72 of a healthy week, DNP week ≈0.54, Doubtful ≈0.02; once a player is
  confirmed active on gameday he is priced at the played-share (~0.95).
- **Strategy tools:** `risk_mode` (maximise P(win), seek variance as an
  underdog), `get_trade_market` (needs/surpluses, acceptance likelihood,
  counter offers), opponent set-vs-best lineup in the briefing.
- **News:** ESPN fantasy, NBC/Rotoworld and CBS player news (`get_player_news`),
  classifier precision 0.98 / recall 0.60 on held-out sentences, per-source
  health and backoff, absence lengths parsed into ROS.
- **Learning loop:** `get_projection_accuracy` and `get_weekly_signal_review`
  grade every logged projection and signal after each week.
- **Robustness:** gameday inactives 184 s → 6 s (bounded upstream reads),
  connection-pool leak fixed, mypy 334 → 0 and blocking in CI,
  `tool_registry` / `database` split into modules, Docker image on Python 3.14.
- Schema v18 → v21.

### Added
- **News classifier recall** (`news_signals`): new flags `multi_week_absence`
  (an absence with a length: "a six-week recovery", "miss at least three
  weeks", "eligible to return in Week 8", placed on IR / IR-bound,
  season-ending; the length is parsed into `weeks` / `return_week` /
  `season_ending`), `snap_share_drop` ("out-snapped by", "dropped to 20
  snaps", season-low snap share, reduced / secondary role, "worked as the
  No. 2"; prices like a lost role) and `game_time_decision` (an availability
  flag); more phrasings for the existing flags ("trending toward
  playing / missing / an absence / a Week 5 start", "multi-week absence",
  "miss consecutive games", "set to miss Week 5", "faded an injury tag", "not
  on the final injury report", "cleared to return from", "favorite to
  start", "spotted at Friday's practice"), plus precision fixes (an active
  "the Pats ruled out Carlton Davis" is Davis's; "despite saying he feels
  ready to play"; "may need a full practice to approach Sunday without a
  designation"; "assuming Barkley is ruled out"; reported speech is not a
  condition; "No." no longer ends a sentence). Two new held-out sets labelled
  from `player_news` before the patterns were scored on them (`holdout2`,
  100 sentences; `holdout3`, 80), 206 dev sentences added; thresholds per
  split in `tests/test_news_classifier_eval.py`. All held-out: precision
  0.84 → 0.98, recall 0.39 → 0.60.
- **Parsed news absence feeds ROS**: `ros.expected_absence(news_weeks=)` --
  precedence ESPN return date > parsed news weeks (counted from the report
  date) > status heuristics; the longer of news and report text wins and
  neither shortens a reserve minimum. Wired for the player himself and for
  absent teammates (`projections._absence_detail`).

- **Gameday decisions override the injury tag.** From the inactives window
  (~2 h before kickoff) until the game ends, every projection (start/sit,
  `analyze_lineup`, briefing, win probability, risk mode's P(win)) reads the
  published decisions (`gameday_inactives`: ESPN gameday notes + Sleeper
  `Inactive`). Officially inactive → 0 and status `Inactive` (must sit).
  Confirmed active → the "might sit" part of the discount goes: our share is
  priced on what a questionable player who plays scores (2023-25 "given he
  played": limited week 0.947 [0.869, 1.028] → 0.95, DNP week 0.819 [0.670,
  0.972] → 0.82, all 0.924 [0.866, 0.986] → 0.92 without a line; never below
  the pre-inactives value; Doubtful-active like the DNP week), Sleeper's
  share drops its questionable shading, no doubtful cap, and a Sleeper zero
  (it zero-projects most doubtful players) falls back to our number. The
  starting QB's decision settles his receivers' coupling
  (`starter_sit_weight(gameday=...)`: active → no cut, inactive → full
  weight, basis `gameday`). Outside a window nothing is fetched (cached
  schedule only); inside, one league-wide read per 5 minutes. New projection
  fields `gameday_status`, `gameday_note`, `gameday_source`,
  `reported_injury_status`.

- **A back's gained role is priced, gated.** A role gain held two games, at
  RB, that no teammate's absence explains (a teammate ahead of him or sharing
  his role who played before the gain and missed one of its games, or one
  back / out now) multiplies this week's Sleeper share by
  `1 + 0.1 × the volume share gain` (`role_shift.UP_STRENGTH`,
  `role_gain` on the projection). Backtest: gated backs 6.280 → 6.188 MAE
  (n=79, better in each of 2023-25), all rows 5.3779 → 5.3770; receivers and
  tight ends still get worse and stay flag-only. Jeremiyah Love ×1.054;
  Emanuel Wilson (Charbonnet, Price out) and Jaylen Warren (Dowdle) are not
  priced.
- **Calibration evals.** `evals/backtest/trend_calibration.py` (returning,
  role-down and gated role-up sweeps, per season), `practice_backtest.py`
  (2023-25 report buckets with bootstrap intervals, QB start rates);
  `signal_history.py --truth sleeper --transitions` scores the live practice
  history against Sleeper's weekly stats with intervals (2026 weeks 3-4: 18
  questionable player-weeks, 0.45 [0.21, 0.74] of their trailing rate — too
  few alone, same direction).
- **Risk-aware lineups (`risk_mode`).** `get_weekly_briefing`, `analyze_lineup`,
  `compare_players_for_slot` (with `roster_id`) and `get_win_probability_lineup`
  take `risk_mode` = `auto` (default) | `neutral` | `seek_variance` |
  `protect_floor`. Auto reads this week's P(win) (points-optimal lineup vs the
  opponent's projected starters, sd from floor/ceiling, QB-stack covariance)
  and the season's playoff odds (`get_playoff_odds`, 2000 sims, cached 30 min
  per league): an underdog (< 45%) or a long-shot season (< 20% playoff odds,
  in a close game) chases ceiling, a favourite (> 55%) protects its floor.
  Explicit seek/protect maximise P(score > a target ½ sd above / below the
  points-optimal expectation). Every response reports `risk_mode`, the reason
  and, when the choice differs from the points-optimal one, the trade-off
  (`risk_adjustment.summary`: "Starting X over Y raises P(win) 41%→44%
  although mean −0.6"). The grade and suggested changes of `analyze_lineup`
  stay on expected points (`risk` block alongside). A bye week no longer
  drops the briefing's lineup (no opponent: chosen on the risk mode alone).
- **Risk-weighted trades.** `find_trade_targets(risk_mode=…)` and
  `analyze_trade(risk_mode=…)`: a long shot weights lineup ceiling
  (`risk.upside_gain`), a contender (>= 60%) the fantasy-playoff weeks
  (`risk.playoff_gain`); the pure ROS delta and the both-sides bar are
  unchanged. `find_trade_targets` gains `per_partner`.
- **`get_trade_market`** (new tool; season 59 / full 76 / offseason 45 tools):
  every roster's needs and surpluses by position from ROS lineup impact, bye
  crunches, injured starters, record, playoff odds and contender / bubble /
  long_shot; your natural partners (their need ∩ your surplus and vice versa)
  with packages pre-scored by `find_trade_targets` and an
  `acceptance_likelihood` (logistic heuristic over their lineup gain,
  FantasyCalc balance, positional need, depth given up, situation, value
  timing — each factor reported); `offer` → 1-3 counter offers that keep your
  gain and raise their acceptance, also as `analyze_trade(...,
  suggest_counters=True)`. ~3-4 s warm for a 12-team league; the first ROS
  call of a process pays the cold Sleeper-week fetch (~15 s).
- **Weekly accuracy loop.** Pre-kickoff projections are logged with the
  signals active at the time (schema v18: `projection_log.signals`); once a
  week is final they are graded against the actual points (league scoring and
  neutral half-PPR) into `projection_accuracy` — by the prefetch loop, by
  `refresh_data(scope=["accuracy"])`, or on demand.
- **`get_projection_accuracy`** tool (in-season and full profiles: 58 / 75
  tools): MAE/bias per position, projection source and signal (with vs
  without), model vs Sleeper vs blend, trend over weeks and an
  interpretation. `evals/backtest/accuracy_report.py` prints the same.

### Changed
- **Code layout (no behaviour change).** `nfl_mcp/tool_registry.py` (~3,900
  lines) now only assembles the tools: the wrappers live in
  `nfl_mcp/tools/<domain>.py` (`nfl_info`, `news`, `athletes`, `league`,
  `waiver`, `trade`, `draft`, `projection`, `matchup`, `lineup`, `injury`,
  `coaching`, `reports`) and the request-DB context in
  `nfl_mcp/tools/_context.py`. `NFLDatabase` (~3,900 lines) is assembled from
  one mixin per concern in `nfl_mcp/db/` (`migrations`, `snapshots`,
  `stats`, `injuries`, `news`, `projections`, `rankings`, `athletes`; the pool
  in `db/pool.py`). Every old import path still works (`tool_registry` and
  `database` re-export). Tool names, signatures, docstrings, schemas, order and
  profile counts (61 / 78 / 46) are unchanged (FastMCP `tools/list` dumps
  diffed); migrations give byte-identical `sqlite_master` on a fresh DB, a
  v10 -> v21 upgrade and a copy of the live DB. Tests patch the one DB seam
  `nfl_mcp.tools._context.get_db`.
- **mypy is a CI gate.** 334 errors -> 0 (annotations and behaviour-preserving
  narrowing; one scoped `type: ignore`); the `typecheck` job no longer
  continues on error, and `nfl_mcp/tools`, `nfl_mcp/db`, `tool_registry` and
  `database` must be fully annotated.
- **AGENT.md tool index is generated.** `scripts/gen_agent_docs.py` writes the
  tool index (name, profiles, module, summary) and keeps the AGENT.md/README
  tool counts and per-section counts in step with the registry;
  `tests/test_agent_docs.py` fails when they drift or a tool is undocumented.
  AGENT.md gained `audit_ir_slots` and `refresh_data` entries and corrected
  section counts.
- `evals/live/validate_draft.py --season` defaults to the calendar season
  instead of a literal 2026; test-side `sqlite3.connect` blocks close their
  connections (no DB `ResourceWarning` on 3.14).

- **Value trajectory on the blended ROS** (`value_trajectory`): the core
  read is now `ros_rate` -- the trailing (unregressed) opportunity rate
  (`per_game_trailing`, new ROS field) against the mean of his next four
  games' Sleeper-first blended ROS points, relative to the position's median
  ratio in the league pool, scaled per position from a new backtest
  (`trend_calibration --only trajectory`: realised on predicted slope RB
  0.94 / WR 0.97 / TE 0.85, 0.62 for a TE with a teammate back). Returning
  teammates / inherited volume ending are kept as the explanation of the
  rate change (their old model-rate sizing, `RETURNING_CHANGE_SCALE`, stays
  only as the fallback without a trailing rate or Sleeper weeks). A rate
  change the market's positional rank already prices counts at 0.4; the
  market gap ranks the blended rate. Call line 0.08 → 0.10; flagged share of
  rostered skill players in the two live leagues 18% / 22% → 19% / 23%.
  Emanuel Wilson: −9% → −44% (sell high). `baseline_source` no longer
  reports the last week's source.
- **Weekly signal review** (schema v21): new tool `get_weekly_signal_review`
  (61 tools in season, 78 in full). For the last graded week and cumulative,
  per signal (practice buckets Q + FP/LP/DNP/single DNP/no line and
  Doubtful, gameday active/inactive, role down/up/gain priced, returning
  teammates, inherited volume, injury exits, QB coupling overall and by the
  starter's sit-weight basis incl. gameday overrides, every news flag,
  projection source, Sleeper disagreement): n, the realised/projected ratio,
  that relative to a baseline (healthy players for injury buckets) with a 95%
  bootstrap interval, bias/MAE vs the rows without it, the implied multiplier
  (current × relative) and a recommendation under explicit minimum-sample
  rules -- read from n≥10, `watch` (keep) below n≥60 or 2 weeks, `review`
  only past both with a ≥10% shift ("Questionable + limited practice
  multiplier 0.72 looks too low: realised 0.88 [0.75, 1.01], n=23 over 1
  week(s) — keep until n≥60 and ≥2 weeks."). Plus the week's biggest misses
  with the signals that were active (one roster's with league_id +
  roster_id). The prefetch's `accuracy` scope runs it after grading and
  stores the JSON summary (`signal_reviews`), so reading it is a lookup.
  `get_weekly_retro(include_signal_review=True)` lists per starter the
  signals that moved his projection and adds the week's recommendations and
  the roster's misses. `signals_of` now also logs the multipliers actually
  applied (practice share, role, availability, news), the gameday decision,
  injury exits, a priced role gain and the QB coupling's sit weight / basis.
  risk_mode choices are lineup-level and not logged per projection.
- **Opponent: set lineup vs best lineup.** The briefing projected the
  opponent's set starters (correct) but said nothing about it, so an
  opponent fixing his lineup read as noise: VLBG week 5 went 53.7 → 80.0
  overnight because his set lineup had Lamar Jackson and Saquon Barkley (Out,
  0 points) and Kyle Monangai in it, swapped for Aaron Rodgers, Tony Pollard
  and Keon Coleman the next day. Win probability and risk_mode still use the
  set lineup (`opponent_projection_basis: "set_lineup"`), now with
  `opponent_set_lineup_points`, `opponent_best_lineup_points` (his best
  lineup from everyone he can still start), `opponent_points_at_risk`,
  `win_probability_if_opponent_fixes_lineup`, `opponent_lineup_issues`
  (empty / bye / Out / inactive / Doubtful / unprojectable / projected-0
  starters), `opponent_best_lineup_changes`, `opponent_set_lineup`,
  `opponent_locked_players` and a one-line `opponent_projection_note`.
  `analyze_lineup` reports the same (`opponent`, and in `risk`) and now
  counts an opponent starter whose game has kicked off at his actual points
  (it used his projection); `get_win_probability_lineup` takes
  `opponent_bench` for the best-lineup figure, counts an opponent's
  `actual_points` once his game has started (warning when missing) and lists
  `opponent_lineup_issues`.
- **News source health** (schema v20). NBC and CBS are HTML scrapes, and a
  redesign answered 200 and parsed to nothing -- a quiet news day as far as
  anything could tell. Every selector now lives in one table per site
  (`NBC_SELECTORS`, `CBS_SELECTORS`) with fallbacks after the primary, and
  each fetch is assessed: `ok`, `degraded` (a fallback selector or feed was
  needed, under half of a page's ten items parsed, some ESPN requests
  failed) or `failing` (an error, or a 200 page that parsed to nothing).
  `news_fetch_state` keeps the health, the reason, parsed vs expected items,
  the last success / error and the failure streak; a failing source waits
  30 min, doubling to 12 h (stored, so a restart keeps it), before the next
  probe, and the other sources always run. Shown in `GET /health`
  (`data_freshness.news.sources`, `warnings`; the overall status is not
  changed by a news source), in `data_freshness.news` (briefing, waivers,
  trades, `refresh_data`), the `refresh_data` news scope (`health`,
  `warnings`) and `get_player_news` (`sources`, `warnings`). NBC's page
  parsing to nothing falls back to its RSS feed (ten items, headline and
  one-line note; the Atom feed is empty and `/api/` / GraphQL are
  disallowed by robots.txt, so the HTML stays the primary). Contract tests
  hold the live pages trimmed to their markup with synthetic prose
  (`tests/fixtures/news_html`), plus redesigned copies. Live: all three
  sources `ok`, NBC and CBS 10 of 10 items parsed.
- **`NFL_MCP_NEWS_SOURCES=-nbc`** switches one news source off (`-name`
  entries drop sources, a list keeps those, `none` stops news polling); a
  "Data sources & terms" section in the README and `.env.example` lists every
  external source, notes that some sites' terms restrict automated access,
  the rate limits / robots.txt handling and the switches (personal use).
- **News classifier evaluation set**: 326 sentences from the stored news
  (`player_news`, `injury_news_history`), hand-labelled per flag and player
  (`tests/fixtures/news_labels.jsonl`: 256 written against, 70 held out and
  labelled before the classifier saw them); `python -m
  evals.news_classifier_eval [--split] [--baseline old.py] [--errors]` prints
  precision / recall per flag; `tests/test_news_classifier_eval.py` holds
  thresholds. Old → new classifier, dev set: precision 0.55 → 0.98, recall
  0.59 → 0.96; held out: 0.60 / 0.17 → 1.00 / 0.33 (recall limited by
  phrasings the vocabulary lacks).
- **More player news sources for the news flags** (schema v19). The news
  flags (`news_signals`) read only the one ESPN injury blurb per player, so a
  role or availability note was overwritten by the next practice line before
  anything read it. New module `news_sources` polls ESPN's fantasy player
  feed (RotoWire notes, JSON, by ESPN athlete id from the 32 team rosters,
  20 ids per request; free agents with recent Sleeper news too), NBC Sports /
  Rotoworld (HTML, 10 s between pages per its robots.txt crawl delay) and CBS
  (HTML, first page) into `player_news`: mapped to the Sleeper id (Sleeper's
  `espn_id`, else exact name + team, the position deciding a shared name and
  never taking a same-name player at another position), deduplicated per
  source on content, kept a season (calibration). `news_fetch_state` records
  each source's last poll (`data_freshness.news`). New `refresh_data` scope
  `news`; the prefetch loop polls every 45 min and every 15 min in the
  game-day windows (`NFL_MCP_PREFETCH_NEWS*`, `NFL_MCP_NEWS_SOURCES`). Live
  first poll: 1,564 items (ESPN 1,434, NBC 120, CBS 10), 6 unresolved, 111 s
  (NBC's crawl delay; ESPN 12.5 s), later polls ~17 s; 99% / 94% of the
  rostered players in the two leagues have an item in the last 7 days.
- **`news_signals` reads every recent item**, not just the blurb: the same
  note from several sources is read once, one flag per player whatever the
  number of items (effects and bounds unchanged, `role_shift` interplay
  unchanged), availability flags only since the week rolled over (Tuesday)
  and only the newest one ("unlikely" Wednesday, "expected to play" Friday
  → expected to play). Each flag carries `source` and `url` with its
  snippet. Quoted phrases now match (`appears "unlikely" to play`, an
  "outside shot at suiting up"); "has not been ruled out", a workload that
  varies "from week to week" and a lead role the note only asks about ("who
  among the duo will be the lead runner") no longer flag. The index is cached
  5 minutes while reports and news are unchanged.
- **`get_player_news`** (all profiles; 60 / 77 / 46 tools): one merged,
  deduplicated timeline per player (names or Sleeper ids, `days`, optional
  `league_id` — alone it lists the league's rostered players with news) with
  the news flags, their effect and per-source freshness.
- `evals/backtest/signal_history.py` reads `player_news` (items published
  before kickoff) next to the blurb history.

- **Doubtful 0.35 → 0.02.** 1 of 60 relevant doubtful players played in
  2023-25 (implied 0.006 [0.000, 0.019], MAE-optimal 0.00; MAE at the live
  value 3.50 → 0.26); 3 of 390 doubtful QB/RB/WR/TE 2018-25 (0.8% [0.3%,
  2.2%]). `injury_status.DOUBTFUL_MULT`. Who counts as unavailable this week
  is now its own threshold (`injury_match.MISSES_WEEK_MAX_MULT` = 0.35), so
  the recalibration does not change availability semantics.
- **Questionable without a practice line 0.9 → 0.74** on both shares
  (`injury_status.QUESTIONABLE_MULT`; Sleeper's `PRACTICE_BLEND_MULT["NONE"]`
  0.80): all questionable players 2023-25 scored 0.736 [0.676, 0.800] of
  healthy (n=583); the live blend priced them at 0.915 (MAE 6.57 → 6.25).
  Unrecognised codes follow it.
- **ROS later weeks are Sleeper-first.** Every week after the current one is
  `0.25 × our rate + 0.75 × Sleeper's projection for that week` (Sleeper
  publishes all weeks of the season), so trades, drops, waivers, FAAB,
  playoff odds and value trajectory price the rest of the season on the
  better projection, not on our model alone. Ours keeps the matchup,
  returning-teammate deflation and inherited volume; Sleeper's share takes the
  role and backup-QB multipliers. A hurt player Sleeper does not project
  stays at 0 until the week it does (its return timeline); weeks without a
  Sleeper number fall back to the model. New fields: `ros_source`,
  `week_sources`, `weekly[].source/model_points/sleeper_points`,
  `sleeper_return_week`, `sleeper_ros`. Weeks are fetched in parallel and
  cached 12 h (`sleeper_projections.fetch_weeks`): ~+0.9 s cold, ~+0.3 s warm
  for a league pool. Backtest (`evals/backtest/ros_sleeper_backtest.py`,
  per-game ROS rate MAE): model 2.79 → 2.69 with Sleeper's current line as a
  flat stand-in (lower bound); 2.04 with each week's own line (upper bound).
- **Questionable players priced by what they really score.** The 2023-25
  official injury reports (nflverse `injuries`: designation + last practice
  day) joined to the walk-forward backtest (`evals/backtest/practice_backtest.py`)
  say a questionable player scores 0.96 of a healthy week after a full
  Friday, 0.72 [0.65, 0.81] after a limited one (a third sit) and 0.54
  [0.41, 0.69] after a DNP week; the blend used to put a limited week at
  ~0.92. Now: our share `QUESTIONABLE_BY_PRACTICE` LP 0.90 → 0.72, DNP 0.65 →
  0.54 (one DNP so far 0.78, the 2026 mix of how such weeks end), Sleeper's
  share `PRACTICE_BLEND_MULT` LP 1.0 → 0.78, DNP 0.75 → 0.59, single DNP 0.90
  → 0.85 (Sleeper already shades a questionable player ~0.92). The value is
  before inactives; one confirmed active scores ~0.95. The briefing passes
  the practice pattern too.
- **Questionable starting QB.** 42% of questionable starters did not start
  (2023-25, n=43; limited Friday 47%, full 0 of 6): `qb_coupling`
  `QUESTIONABLE_WEIGHT` 0 → 0.4, limited 0.45, full / "expected to play" 0;
  the DNP-week weight (0.75) and Doubtful (0.75) are consistent and kept.
- **Returning teammate.** `RETURNING_KEEP_WEIGHT` 0.5 → 0.6 — the
  rest-of-season optimum of a sweep that now includes a WR back for a TE
  (`evals/backtest/trend_calibration.py --cross-position`, 1,974 rows: MAE vs
  the next four games 3.470 → 3.468; realised drop −10.7% vs predicted
  −10.7%). The sell-high signal is scaled to the realised size of the drop
  (`value_trajectory.RETURNING_CHANGE_SCALE`: RB/TE 0.95, WR 0.75). Live,
  T.J. Hockenson −24% → −18%, Warren −14% → −12%, Doubs −18% → −11% (all
  still sell-high), Emanuel Wilson −9.3% → −7.9% (now hold).
- **Role shifts.** Re-swept: a lost role's floor `MIN_MULTIPLIER` 0.80 → 0.85
  (better in 5 of 6 position-seasons); strength 0.3 and
  `POST_BREAK_WEIGHT` 1.5 confirmed.

### Fixed
- `asyncio.gather(return_exceptions=True)` loops now treat any `BaseException`
  (e.g. a child's `CancelledError`) as a failed result instead of passing it on
  as data; `get_fantasy_context` reports `unexpected_error` instead of a null
  `error_type` when the league fetch fails without one.
- **`get_gameday_inactives` no longer hangs.** It ran past the MCP client's
  300 s on 2026-09-27. Root cause: with the stored injury reports older than
  the adaptive TTL (2 h on game days) the tool ran the full ESPN injury crawl
  inline -- ~1900 requests behind the ESPN limiter, measured 185 s -- after
  the ESPN gameday notes and the 5 MB Sleeper dump, also inline, one after
  another, 30 s timeouts each. Now the published list and the injury report
  are read at once, every read is bounded (12 s for the feeds, 6 s for the
  crawl), a read that misses its budget keeps running in the background
  (one per key; concurrent callers share it; a later call waits at most
  1-2 s for it) and fills the cache for the next call, and an older copy
  stands in (stored injury reports, a Sleeper dump up to 6 h, ESPN notes up
  to 3 h). The answer says so: `partial`, `timed_out_sources`,
  `stale_sources`, `injury_report_stale`. A fresh Sleeper dump (< 30 min) is
  never refetched. Measured on a DB copy with 3 h old injury reports: 184.5 s
  -> 6.0 s (then 1.0 s while the crawl finishes); a simulated window with
  slow feeds (notes 20 s, dump 25 s, crawl 60 s): 105 s -> 12 s, 2 s on the
  next call. `get_injury_report` and its practice refresh use the same
  bounded read.
- **The projection path never blocks on the gameday feeds.**
  `gameday_statuses` (#259) waits at most 3 s for a cold read and 1.5 s for
  an expired one (then serves the older copy, up to 30 min); a partial read
  is retried after 30 s.
- **SQLite connections are closed.** `DatabaseConnectionPool.close()` left a
  connection that was borrowed at the time open forever (it went back into
  the drained pool); it is now closed on return and the pool reopens on
  demand. A pool dropped without `close()` closes its idle connections
  (finalizer). A connection whose PRAGMA setup failed is closed. Borrowing
  past the idle connections no longer blocks 5 s on the event loop's thread
  before opening the one the limit allows. `NFLDatabase` is a context
  manager. Tests close every pool they open (autouse fixture) and
  `with sqlite3.connect() as conn` (which does not close) became
  `closing(...)`. Python 3.14 suite warnings: 310 -> 4 (also replacing the
  deprecated `asyncio.iscoroutinefunction`); `-W always::ResourceWarning`:
  ~500 unclosed-database warnings -> 8 (all from `with sqlite3.connect()` in
  three test files touched by other open work). The suite runs in ~20 s
  instead of ~37 s. `tests/test_db_connection_leaks.py` runs with
  ResourceWarning as an error.
- **Cheaper cold ROS / trade calls.** The nflverse weekly stats CSV is
  downloaded once per season and shared by the defense rankings, the offense
  rankings and the game logs (was up to four downloads, ~8 s, per cold call);
  `get_matchups` answers are reused for 30 s and concurrent asks share one
  fetch (the trade market fetched and enriched every remaining week twice);
  `slot_accepts` is memoised and `optimal_lineup` reads each player's value
  and position once (~2M calls per trade search). On a DB copy, cold: ROS
  10.7 s -> 8.5-9.4 s, get_trade_market 16.8 s -> 11.7 s, find_trade_targets
  15.8 s -> 10.4-14.6 s; warm: 1.7 -> 1.3 s, 4.1 -> 2.6 s, 2.6 -> 1.3 s.
- **Handcuff map.** Already parallel and cached since #229 (0.4-0.9 s cold,
  instant warm on a DB copy); each team's depth chart now has an 8 s timeout
  (`partial` + `timed_out_teams`), an expired chart (up to 3 days) stands in
  when ESPN is slow, and the ~400 KB page is parsed off the event loop.

- **News flags: precision and recall** (`news_signals`).
  `designated_to_return` now means an IR / PUP / NFI return only (designated,
  21-day window, activated / reinstated from a reserve list); a plain
  "resumed practicing" / "returned to practice" (Pollard, Swift, Goedert in
  week 5) is the new `practice_progress` flag (this week's news, no effect).
  `value_trajectory` still reads a return to practice as a return for a
  player on IR / PUP / NFI, and the returning-teammate logic reads both for
  an unavailable teammate (`RETURN_CUE_RE`), so neither changes. Losing the
  work is `benched`: "watched Monangai dominate touches" after a fumble,
  "didn't see the field again", "saw his snaps dwindle", "lost work to";
  the teammate who "dominated the touches / carries / looks" is `lead_role`.
  "(coach's decision) inactive" / "healthy scratch" is the new
  `inactive_healthy_scratch` (reported, no effect -- a backup's routine; the
  gameday inactives settle a starter) instead of `benched`; "(foot) is
  inactive" is `ruled_out`. A phrase inside a condition ("if Hall can't go,
  Allen would be the lead back", "if he's not cleared to play", "could be
  primed for a workhorse role if ...") is `conditional`: a conditional lead
  role counts at half weight, other conditional flags not at all
  (`get_player_news` timeline: `lead_role?`). A role named as a title
  ("bell-cow running back Jonathan Taylor", "lead back Breece Hall") is the
  named player's. Gone: "elevated week-to-week", "a week-to-week role",
  "more day-to-day than week-to-week", "ruled out of bounds", "prior to
  being ruled out", "The Eagles will play Week 5 with", a plain "snap count".
  New phrasings: "more likely than not to sit out", "likely to miss a second
  straight game", "will miss a second contest", "in the clear for", "expect
  him to play", "on track to avoid an injury designation", "make the Week 5
  start", "could manage his snaps", "well under a full workload". Live,
  week 5: Pollard `designated_to_return` (a teammate's note) →
  `practice_progress` + `expected_to_play` ("Expect him to play in Week 5");
  Swift `designated_to_return` → `practice_progress`, `committee` ("ceded 30
  carries to Monangai"), `benched` (the week-4 fumble note); Monangai gains
  `lead_role`; Huntley's `lead_role` now from "trending toward the start",
  not "would be in line to start".
- **`get_cbs_player_news`** parsed CBS's page with guessed selectors and
  returned headline/description fragments without player, team or position;
  it now reads the real list (`news_sources.parse_cbs`): player, position,
  team, headline, text, approximate time, link. CBS serves only its first
  page (ten items) to non-browser clients.

## [0.9.5] - 2026-10-08

0.9.0 gave the tools the league's real scoring and real practice data. This
release makes the recommendations follow the *trends* in that data: who is
losing a role, whose teammate is coming back, which quarterback is about to
sit, and when to sell or buy.

15 PRs (#239–#253). The headline: **the server measured role changes and
returning teammates, but no recommendation used them.** A runner benched after
a fumble, a receiver whose volume only existed because the WR1 was hurt, a
wideout losing his quarterback — all were projected forward unchanged. Now
projections, waivers, drops and trades price them, and tell you why.

- **Trend-aware projections**: lost roles (`role_shift`), returning-teammate
  deflation (weekly and ROS), injury-shortened games excluded from the volume
  base, practice reports applied to the blended projection, QB↔pass-catcher
  coupling (incl. a Questionable QB with a DNP streak), news-text signals.
- **Trade tools**: value trajectory (`sell_high` / `buy_low` with reasons,
  ~15–20% of rostered players flagged) and package search (2-for-1, 2-for-2,
  optionally 3-for-2) in `find_trade_targets`.
- **Data you can trust right after a move**: Sleeper CDN copies older than 30 s
  are bypassed, one shared roster for every tool, `get_transactions` reads the
  previous leg, ESPN return dates stored (schema v17), practice rows dated
  correctly, injury crawl 32 → 3 minutes.
- **New tools**: `refresh_data`, `get_player_ownership`.
- Backtested where history exists (2023–25): blend MAE on rows with a lost
  role 5.41 → 5.36, with a returning teammate 4.90 → 4.87, WRs with a weak
  backup QB 5.10 → 4.89. Practice and news weights are heuristics; history
  tables now collect the data to calibrate them.

### Added
- **`get_player_ownership(league_id, players)`** (all profiles: season 57,
  full 74, offseason 45 tools). Per name: `player_id`, `team` ("FA" without
  an NFL team) and `status` — `rostered` (roster_id, owner, team_name, slot
  incl. IR / taxi), `free_agent` / `on_waivers` with `waiver_timing` (the
  game-lock / clear-day estimate `get_waiver_targets` uses; a teamless player
  has no game lock, only a recent drop holds him), or `unrostered` when the
  lock cannot be told. Names resolve with `lineup_tools.name_candidates(...,
  include_free_agents=True)` — players without an NFL team count, fantasy
  positions first, two exact-name fantasy players are `ambiguous` with every
  candidate and its roster — and a name matching nobody is `unresolved`, never
  a free agent. Rosters are the shared fresh copy (#252); a snapshot too old
  for availability is an error. An ad-hoc check had called Tyreek Hill (no
  NFL team) a free agent in both leagues because the name lookup was filtered
  on team; he is rostered in both.
- **Unsigned free agents named in `get_waiver_targets`.** Players without an
  NFL team stay out of the ranking (no game to project), but the
  fantasy-relevant ones (skill position, active, news in the last 30 days,
  Sleeper rank <= 300; `player_pool.unsigned_free_agents`) are listed under
  `unsigned_free_agents` with an `unsigned_note`, instead of vanishing.
- **Signal history (schema v17).** `practice_report_history` keeps every
  distinct practice row (player, day, status, source — also those the live
  table refuses or later replaces) and `injury_news_history` every distinct
  injury/news blurb (player, text, `date_reported`, source, return date),
  append-only and deduplicated on content; seeded from the live tables on
  upgrade. Pruned by `prune_old_data` after a year but never inside the
  current season (~1 MB on the live database at seed time, a few hundred KB
  a week). `evals/backtest/signal_history.py` rebuilds the practice week and
  news flags as known at kickoff and reports the multiplier the outcomes
  imply against `PRACTICE_BLEND_MULT` / `news_signals.EFFECTS`, once a few
  weeks are collected (`--counts` shows what is there).
- **ESPN return dates.** The injury crawl keeps ESPN's `details.returnDate`
  (`player_injuries.return_date`, also on `injury_history` rows); it reaches
  `ros.expected_absence` through the injury index (`ros_input`,
  `projections._report_absence`), so Caleb Williams (Out, back 10-18) costs
  two weeks rather than one. ESPN fills a date on nearly every report — for
  a reserve list often just the next game — so on IR/PUP it never shortens
  the minimum stint.
- **PUP / NFI since preseason.** These lists only carry over from camp, so
  ROS counts their minimum stint from week 1 (`expected_absence(...,
  season_week=)`) even with no recorded placement; from week 5 the ESPN
  return date or "this week" decides. Zach Charbonnet (PUP-R, back 10-15):
  4 → 1 week.
- `refresh_data` scope `usage` (the last completed week's usage stats).
  `get_data_freshness` — and so `refresh_data`, the briefing's
  `data_freshness` and `/health` (`database.data_freshness`) — reports
  `schedule` (new `schedule_games.updated_at`) and `snaps` ages too.
- **QB ↔ pass-catcher coupling.** New `qb_coupling` module: a WR whose
  starting QB (top QB by market rank) is Out / IR / suspended is multiplied
  by the backup's tier (low 0.87, mid 0.90, starter-grade 1.0; Doubtful at
  75%) on Sleeper's share — whose line did not move for Egbuka with Mayfield
  out — and, scaled by the share of his trailing games the starter played,
  on ours. TEs are flagged, not cut; a QB whose top-two pass catchers are
  Out/Doubtful gets `teammate_context` and −5 confidence, no multiplier.
  `qb_context` / `teammate_context` with reasons; ROS carries the
  multiplier through the starter's expected absence. Backtest
  (`sleeper_blend --qb-coupling`, 2023-25): WR with a low/mid backup
  (n=396) blend MAE 5.103 → 4.887, bias +0.82 → −0.34; a uniform cut on the
  other WRs does not help, TEs (+17% vs the blend) and the QB side showed no
  cut worth making.
- **News-text signals.** New `news_signals` module: a rule-based,
  negation-aware classifier over the stored report text (own blurb plus
  teammates' blurbs that name the player) → `news_flags` (`benched`,
  `committee`, `lead_role`, `limited_snaps`, `week_to_week`,
  `designated_to_return`, `expected_to_play`, `unlikely_to_play`,
  `ruled_out`) with snippet, date and recency weight (half-life 4 days).
  Benched / committee / limited snaps take a small multiplier on our share
  only (floor 0.80; skipped when `role_shift` already found a lost role),
  lead role / expected to play add confidence. On projection and ROS rows;
  `player_news(db, name, team)` for other modules. Not backtested — the
  table keeps only the latest blurb, so there is no history.
- **News in the value trajectory.** `benched` / `committee` / `lead_role`
  are a soft role signal (±0.04 × recency, never a call alone, never on top
  of a usage read the same way); a player's own `designated_to_return`
  shortens a reserve absence to two games, so his return reads as buy-low.
  Flag rate in both live leagues stays at 14% / 15%.
- **Trend-aware waivers and drops.** `role_security` (−2..+2 with reasons:
  role read, news, volume borrowed from an absent or returning teammate) on
  every waiver target and drop candidate; targets rank by
  `rank_score = upgrade + 0.75 × role_security`, drops' keep score moves
  0.08 per unit, and a paired drop's note says why.
- **Trend-aware projections.** New `role_shift` module reads the last one or
  two played weeks against the ones before (snap, carries and target share,
  red-zone opportunities; byes and missed weeks skipped) and classifies
  `role_up` / `role_down` / `stable` / `insufficient_data`. A lost role
  multiplies Sleeper's share of the blend (RB/WR, bounded 0.80–1.0) and
  weights the model's volume from the break week; a gained role is flagged
  only. Projections carry `role_trend`, `role_multiplier`, `role_flags`
  ("carries share 57%→28% (week 4)"). Backtest (2023-25, n≈8k): blend MAE
  5.387 → 5.379, on the role_down rows 5.408 → 5.357.
- **Returning teammates.** A teammate ahead of a player (or one who shared his
  role) who missed some of his recent games and is back or due back no longer
  leaves the player's inflated volume projected forward: from the teammate's
  return — this week, or in ROS from his expected return (report text,
  designated-to-return, reserve minimum) — half the rate comes from their
  games together. `breakdown.returning_teammates`, `deflated_volume`,
  `deflated_base_ppg`; ROS reports `returning_teammates` and
  `per_game_until_return`. An out teammate whose absence is already in the
  player's trailing games no longer adds vacated volume on top. Backtest on
  the 1.7k affected rows: model MAE 5.26 → 5.15, blend 4.90 → 4.87.
- **Practice on the blend.** A questionable player's practice week now also
  discounts Sleeper's share (`breakdown.practice_blend_mult`: one DNP 0.90,
  DNP on two or more days 0.75, LP after FP 0.95); our share keeps its own
  practice multiplier, so nothing is charged twice. A DNP week moves the
  blend to ~0.72 of healthy instead of ~0.91. Heuristic (no practice
  history to backtest).
- **Value trajectory (sell-high / buy-low).** New `value_trajectory` module:
  where a player's trade value is headed over the next ~3 games — a teammate
  due back (the backup's rate before vs after the return), inherited volume
  ending, his own return from a multi-week absence, a two-week role shift,
  and our per-game rank against the FantasyCalc positional rank
  (`market_gap`). Output: `trajectory` (rising / falling / stable),
  `signal` (buy_low / sell_high / hold), `expected_value_change`
  (pct, per game, ROS points), `change_week`, `reasons` ("Rico Dowdle (PIT)
  back this week — Jaylen Warren's 12.9 pts/game came without him; 11.8 with
  him (carries 15.1→10.7/game)"). A role that grew while a teammate was out
  is not read as rising; a market rank above ours is not held against a
  rising role. The hard signals (teammate back, inherited volume ending, own
  return) carry the calls; a role shift or a market gap alone never makes
  one, only both agreeing. Calibrated on two live 12-team leagues (week 5):
  31% / 32% of rostered players flagged before, 15% / 15% after. Heuristic
  thresholds (named constants), no backtest yet.
  `get_ros_projections` returns `value_trajectory` per player (ranked
  against every rostered player in the league; `include_trajectory`).
- **Package trades in `find_trade_targets`.** New `max_package_size`
  (default 2): 2-for-1, 1-for-2 and 2-for-2 (3-for-2 / 2-for-3 at 3),
  built from each side's surplus (players who start in under half the
  remaining weeks) plus at most one starter, an upgrade required on the
  receiving side, padding skipped, the screen capped; both sides must still
  gain on the ROS lineup. A full roster receiving more than it sends drops
  its least valuable active player (`your_drops` / `their_drops`).
  Package search adds well under a second on a 12-team league (live:
  0.6–0.9 s at size 2, 2.2 s at size 3; the ROS projection is ~10 s of the
  total). Results in `package_proposals` and `package_search`.
- **Timing in the trade tools.** `find_trade_targets` ranks proposals by
  your gain plus a small timing bonus (0.25 pts/week per sell_high sent or
  buy_low received, minus the reverse), reported separately in `timing`
  and `rank_score` and never used for the both-sides bar; each player
  carries his `value_trajectory`. `analyze_trade` returns `value_trajectory`
  per traded player and `timing_notes` per side ("You are selling high on
  Jaylen Warren (…)"); the ROS lineup change stays the verdict.

- `refresh_data` tool (every profile): runs the prefetch's injuries /
  practice / athletes / schedule / snaps refreshes on demand, regardless of
  `NFL_MCP_ADVANCED_ENRICH`, with per-scope counts, durations and resulting
  freshness; `background=True` + `job_id` polling for long crawls.
- `evals/backtest/sleeper_blend.py`: model vs Sleeper vs blend, weight sweep,
  band coverage and start/sit accuracy; Sleeper history fetched once and
  cached (network on first run).

### Changed
- **One refresh path.** The prefetch loop runs `data_refresh`'s scope
  functions (`run_scope`) instead of its own copies of the fetch-and-write
  code — the same writes as `refresh_data` (injuries pruned only for
  completely crawled teams), the same cadence (practice not on Sundays ET,
  usage from week 2, athletes on their interval), and a scope one side is
  refreshing is reported `already_running` by the other.
- **Weekly projections are Sleeper-first.** `projected_points` is now
  `0.25 × our model + 0.75 × Sleeper's projection` (priced in the league's
  scoring) in every tool — project_players, start/sit, analyze_lineup, the
  briefing, waiver targets, trade tools, ROS's current week and K/DEF
  streaming — through one code path. Backtest (2023-25, weeks 3+, n≈8k, truth
  priced in the same scoring): MAE 5.69 (old model) → 5.39, Spearman 0.51 →
  0.565; start/sit "higher projection wins" at an 8+ point gap 80% → 86%.
  Each projection reports `model_projection`, `sleeper_projection`,
  `blend_weights` and `projection_source` (`sleeper_blend` / `model_only` /
  `bye`); without a Sleeper number the model alone is used, with a warning.
- A player Sleeper lists without points (benched, inactive) projects 0 when
  his team is published; Out and byes are 0 regardless; questionable only
  discounts our part; doubtful is capped.
- Our weekly model regresses the opportunity rate toward the rank bucket
  (2 games-equivalent, as ROS does): early-season 2-game samples no longer
  inflate it (Kenneth Walker week 3: 31.6 → ~20 blended).
- QB volume: pass attempts shrink 3 pseudo-games toward 30.6, pass-per-attempt
  prior 0.43, 8-game lookback (QB weekly bias +0.30 → −0.01; ROS top-12 QB
  MAE 3.75 → 3.25).
- Floor/ceiling widths re-measured around the blend (QB 0.47, RB 0.62, WR
  0.68, TE 0.71, K 0.58, DEF 0.78); kicker tiers follow measured means (no
  9.5 peak at 24-28); QB rank buckets 4-8 / 9-12 lowered to 19 / 17.
- Sleeper second opinion: `consensus` is the blend, `disagreement` compares our
  model with Sleeper.

### Fixed
- QB coupling: a Doubtful starting QB now counts at 0.9 (was 0.75) — 8 of 9
  doubtful starters sat in 2023-25 and 99% of all doubtful skill players did.
  Questionable + DNP week and the news-based sit weight stay at 0.75 (now
  their own constants instead of aliases of the doubtful weight).
- **QB coupling for a Questionable starter who is not practising.** Receivers
  were cut only for an Out / IR / suspended (full) or Doubtful (75%) starting
  QB; Lamar Jackson (Questionable, DNP Wednesday and Thursday, "only an
  outside chance to play") left Zay Flowers at 14.7 with no `qb_context`.
  `qb_coupling.starter_sit_weight` now reads status + this week's practice
  line + report flags: Questionable with `QUESTIONABLE_DNP_DAYS` (2) DNP days
  ending on a DNP, or a recent "ruled out" / "unlikely to play" with no
  limited / full day since, counts at `QUESTIONABLE_DNP_WEIGHT` /
  `QUESTIONABLE_NEWS_WEIGHT` (= Doubtful's 0.75); Questionable with a
  limited / full latest day (or a recent "expected to play") is no cut;
  Doubtful / Out unchanged. The practice line is the stored days plus the day
  the current report blurb names (`practice_reports.lookup_practice_with_note`),
  since the table lags the ESPN note. `qb_context` reports
  `starter_sit_weight`, `starter_sit_basis`, `starter_practice` and a reason
  ("Lamar Jackson Questionable, DNP Wed/Thu — 75% weight: Tyler Huntley (low
  backup, …) throwing: x0.902"); Flowers 14.7 → 13.3. When the report says
  "multiple games" / "week-to-week" (`ros.multi_game_phrase`, or a
  `week_to_week` news flag) the cut persists in ROS for
  `WEEK_TO_WEEK_GAMES`. The backtest (`sleeper_blend.py --qb-coupling`) is
  unchanged — it has no practice history, so these rows are not in it.
- Practice / news text: "remained absent from practice", "missed practice",
  "was out of practice" are DNP in ESPN notes; "could miss multiple games"
  is `week_to_week` (and two games for an Out player in
  `ros.expected_absence`); "only an outside chance to play" is
  `unlikely_to_play`.
- **Stale roster right after a trade.** Sleeper serves `/rosters` through
  Cloudflare (`s-maxage=300, stale-while-revalidate=300`; matchups and
  transactions `s-maxage=60`), so a "live" fetch could return a copy up to ten
  minutes old: after a 2-for-2 trade `analyze_lineup` still benched the
  departed players, never listed the new ones and said `stale: false`, while
  `get_bye_week_plan` a moment later had the new roster. Sleeper GETs for
  rosters, matchups and transactions now read the CDN's `Age` header and
  refetch from the origin (cache-busting query) when the copy is older than
  30 s. `get_rosters` keeps one shared copy for 20 s (concurrent callers share
  the fetch), so lineup, briefing, waiver, trade and bye-plan tools in one turn
  read the same league; a completed transaction newer than that copy (seen by
  `get_transactions` / `get_league_changes`) drops it at once.
  `snapshot_age_seconds` / `snapshot_fetched_at` now give the data's real age
  on live responses too, and data still older than 2 min is `stale` with a
  warning. The week's matchup starters are used only when every one of them is
  on the roster (`set_starters`) — a pre-trade matchup copy no longer grades a
  lineup the team no longer has (analyze_lineup, weekly briefing, gameday
  inactives, league changes).
- **Value trajectory: a teammate due back soon reads as a sell-high again.**
  Emanuel Wilson (SEA) was a `hold` with Zach Charbonnet off PUP next week.
  Three causes:
  1. The horizon gate took the *longest* return among the teammates due
     back, so Jadarian Price (IR, 4 games) hid Charbonnet. The first return
     inside `TRAJECTORY_HORIZON_GAMES` now sets `change_week`, and teammates
     back later are named in the reason.
  2. A teammate's absence ignored the PUP / NFI preseason rule from #250,
     because `_starter_absence` was called without the week. Charbonnet read
     4 games out instead of 1. `ros._starter_absence(..., season_week=)` is
     now passed the week by `projections._teammate_return_games`, the backup
     QB's `games_out` and `ros._inherited`.
  3. The drop was measured from the ROS rate until the return, which is
     regressed toward the rank prior. For a backup with no games next to the
     starter, the post-return rate falls back to that same prior, so no drop
     showed (9.92 → 9.43). ROS now reports `per_game_recent`, his unregressed
     trailing rate, and the trajectory measures the drop from the higher of
     the two. That is what the market prices.

  Live, week 5:
  - Wilson: hold → sell_high, −9.3%.
  - Warren: −8.6% → −14.2%.
  - Doubs: −13.6% → −17.6%.
  - Hockenson: −13.9% → −24.0%.

  Flag rate: Ropeway 14.7% → 18.6%, VLBG 16.3% → 20.2%.
- **Name lookups pick the fantasy player, not a namesake.**
  `get_ros_projections(player_names=["Justin Jefferson"])` took the first
  exact name match with a team — Cleveland's linebacker — and returned ROS
  71.7 at a flat 8.0 a game with no value trajectory (an LB is not ranked).
  Names now resolve through `lineup_tools.name_candidates` (team/position
  hint, fantasy position on a team, active, Sleeper's `search_rank`); a name
  shared by several fantasy players is priced as the best match with a
  `warnings` entry naming the others. Jefferson: ROS 71.7 → 118.8 (13.1 a
  game, WR, trajectory ranked against the league pool).
- **`project_players` resolves bare names.** A string or a dict without
  team/position used to project as a 0-information placeholder (8.0,
  `model_only`). It is now resolved from the athlete cache first; anything
  that cannot be (no match, no NFL team) is left out and listed in
  `unresolved` with a warning — never priced as a placeholder. The tool also
  accepts plain strings.
- **Injury exits read on any database handle.** `role_shift` looked up the
  injury history only on the server's shared database, so a projection on
  another handle priced Ja'Marr Chase's 20%-snap week as a lost role (ROS
  103.9 vs 134.7); the caller's handle is now passed through, and ROS hands
  the weekly engine its database (a ROS call first after a restart left it
  without one).
- **Backup QB named from the depth chart.** `qb_coupling` names the backup
  from Sleeper's `depth_chart_order` (then the market depth): "Baker
  Mayfield Out — Jalon Daniels (low backup, unranked by the market)" instead
  of "an unranked backup", with `backup_tier_source` and
  `backup_sleeper_rank`. Tiering an unranked backup by his rank among the
  week's Sleeper QB projections was backtested and rejected (`sleeper_blend
  --qb-coupling --qb-sleeper-tier`: WR MAE 4.968 → 5.112 — Sleeper's top-24
  backups left their WRs at 0.772 of the blend), so they stay "low" and the
  backtest numbers are unchanged. The backtest falls back to nflverse's
  `stats_player` release for 2025.
- **Practice snapshot dating.** NFL.com's page has no report date; a
  snapshot taken before the 16:00 ET cutoff was always dated yesterday, so a
  team posting early overwrote yesterday's row with today's report (Brock
  Bowers' Thursday LP became Friday's DNP, 2026-09-26). A pre-cutoff snapshot
  that differs from yesterday's stored report — or arrives on the week's
  first report day — is now dated today. A page showing another week's game
  (the next week's page still shows the last one on Monday/Tuesday) is
  skipped: it had re-stored 618 last-week rows under the new week, which
  migration v17 moves back by their game date.
- `get_all_current_injuries` returns `date_reported` (news signals read it
  for recency and treated every blurb as undated).
- **Injury-shortened games are not a lost role.** `role_shift` skips a
  played week whose snap share fell below 60% of his prior mean when an
  injury designation started with that game (a non-Active report within two
  days after kickoff, Active or nothing before it) or he missed the next
  game (`injury_exit_weeks`; rows marked `injury_exit`). Ja'Marr Chase
  (concussion, 30% of snaps) and Justin Jefferson (12%, then out) no longer
  read as role_down, so the weekly role_down multiplier stops penalising
  them; a healthy benching (D'Andre Swift) still does.
- `analyze_trade` no longer calls a trade "unfair" / "significantly
  lopsided" when both ROS lineups improve: the verdict says market values
  lean one way ("expect a counter-offer") and the warning names the market,
  not the trade.
- Injury-shortened games (`role_shift` `injury_exit` weeks) are left out of
  the opportunity base like a missed game (`breakdown.injury_exit_weeks`),
  also when the role read has too few weeks: Justin Jefferson's 12%-snap
  week 3 had his base at 7.0 per game, now 12.2 (blend 10.5 → 13.0).
- ROS: an Out player whose report says "week-to-week" is expected out two
  games, not one.
- `get_waiver_targets` hands the database to the projection engine, which
  otherwise ran blind (no teammate statuses, depth pricing or news) when
  waivers were the first tool called.
- `analyze_lineup`: suggestions follow the optimal lineup's move chains, so a
  fill is always slot-legal ("move Washington FLEX→WR, start Wilson at FLEX",
  not "fill WR with Wilson (RB)") and each swap is paired with the starter it
  displaces. Swaps under the 2-point noise bar are listed in
  `marginal_changes` instead of vanishing while `optimal_lineup` made them.
- `get_transactions` (and the waiver log / fantasy context) for the current
  week also reads the previous leg, deduped by transaction_id: Sleeper files
  the Wednesday waiver run under the leg it closes.
- `analyze_trade`: positional need comes from rest-of-season lineup impact
  (`positional_needs_basis: ros_lineup_gain`), and a side whose ROS lineup the
  trade does not raise gets no positional-fit bonus.
- Injury crawl: ESPN's core API gets its own 600/min limiter (was paced at
  the site API's 120/min — 16-30 min per crawl), list pages hold 200 reports,
  and the athlete-name cache is seeded from stored reports.
- Prefetch refreshes athletes when the table is older than its interval by
  wall clock (the cycle count stalls while the host sleeps).
- Evals scored truth with nflverse `fantasy_points_ppr` (INT −2, dropped
  fumbles / 2-pt columns, 2025 interceptions read as 0) while the model
  predicts Sleeper defaults; truth is now priced by `ScoringModel` on the full
  stat line.

## [0.9.0] - 2026-09-23

0.8.5 fixed how start/sit ranked players. This release fixes what they were
ranked *on*: the league's real scoring, real practice reports, real byes and
kickoff locks, a rest-of-season horizon, and injury data that no longer
silently disagrees with itself.

31 PRs (#207–#237). The headline: **injury, practice and roster data were
joined, validated and cached wrongly in ways that looked like healthy answers.**
ESPN and Sleeper ids were compared with each other, so injured starters came
back with no status and "fully practising"; practice reports were fetched and
then rejected by validation on every prefetch cycle; a partially fetched injury
feed marked Out players Active; and a failed Sleeper call quietly answered
waiver questions from a days-old roster snapshot. Each of those now either
gives the right answer or says it can't.

**Breaking:** the MCP tool surface was consolidated (86 → 72 tools, 55 in the
default profile). See *Changed* for the rename table.

### Added

- **Full league scoring** (#219) — every Sleeper `scoring_settings` key (INT, sacks, fumbles, first downs, 2-pt, reception premiums, yardage bonuses, K distance tiers, DEF points-allowed tiers) prices projections, market values and trade/FAAB gains. Each tool reports `scoring_used`.
- **Rest-of-season projections** (#223) — `get_ros_projections` and a ROS engine (`ros.py`) used by trades (default horizon), waiver drops, IR audit and FAAB: every remaining week in league scoring, byes and injury absences at 0, fantasy-playoff weeks reported separately. Trade deadline awareness in `find_trade_targets`.
- **Real practice reports and gameday inactives** (#222) — official NFL.com weekly report (with dated ESPN notes as fallback) replaces practice status guessed from the injury designation; published inactives in `get_gameday_inactives`.
- **Kickoff locks and waiver-priority strategy** (#220) — lineup tools report `kickoff` / `kickoff_local` (Europe/Vienna) / `locked` and never move a started player; `waiver_rules` + `priority_strategy` (claim_now / add_now / wait / dont_bother) for rolling-priority leagues.
- **Weekly retro and league changes** (#221) — `get_weekly_retro` (actual vs pre-kickoff projection, points left on the bench, hindsight lineup) and `get_league_changes` (what moved since your last check). Schema v15: `projection_log`, `league_checks`.
- **Usage trends, Sleeper second opinion, K/DEF start/sit** (#224) — `get_usage_trends` (target/air-yards/snap share, WOPR, RACR, red-zone); Sleeper's projection as a labelled `consensus`/`disagreement`; K/DEF in start/sit, compare and full lineup.
- **Continuous matchup factor** (#226) in league scoring from week 2, instead of 1.0 until every defense had four games.
- **`audit_ir_slots`** and a briefing `unavailable` list (#212); **`get_bye_week_plan`** (#232).
- **Tool profiles** (#232) — `NFL_MCP_TOOL_PROFILE` = `season` (default, 55) | `offseason` (43) | `full` (72).
- **Co-owner support** (#235) — every `user_id` roster lookup also matches `co_owners`.
- **Median-game leagues** in playoff odds; `failed_weeks` reported instead of silently simulating fewer games (#235).

### Changed — MCP tool surface consolidated (86 → 72 tools; 55 in the default profile)

Overlapping tools made tool routing worse. Each remaining tool answers one
question; the removed tools' behaviour is a parameter or section of the kept
one. Underlying Python functions are unchanged.

| Removed tool | Now |
|---|---|
| `get_strategic_matchup_preview`, `get_season_bye_week_coordination`, `get_trade_deadline_analysis`, `get_playoff_preparation_plan` (canned stubs) | `get_bye_week_plan` (new, real); trade deadline in `find_trade_targets` / `get_bye_week_plan` |
| `get_team_injuries`, `get_high_confidence_injuries` | `get_injury_report(teams, min_confidence, severity, since, limit)` |
| `get_waiver_wire_dashboard`, `check_re_entry_status` | `get_waiver_log(sections=[log, summary, re_entries], player)` |
| `get_game_environment`, `analyze_roster_vegas` | `get_vegas_lines(teams)` → `team_environments`; `get_vegas_lines(league_id, roster_id)` → `roster` |
| `project_player` | `project_players` with a one-element list |
| `get_player_value` | `get_player_values(players=[...])` |
| `get_playoff_sos` | `get_strength_of_schedule(playoff_weeks=True, league_id)` |
| `get_roster_recommendations` | `get_start_sit_recommendation(players=[...])` |
| `analyze_full_lineup` | `analyze_lineup(league_id, roster_id)` (or `lineup=` for a hypothetical) |
| `get_matchup_difficulty` | `get_defense_rankings(opponent_team=...)` |

- `NFL_MCP_TOOL_PROFILE` = `season` (default, 55) | `offseason` (43) | `full` (72); logged at startup, reported in `/health`.
- Start/sit, compare and matchup/Vegas roster views look up team, position, opponent and snap share server-side; `target_share`, `snap_percentage`, `practice_status` and `projected_points` are no longer caller inputs.
- `get_cbs_projections` drops the week parameter CBS ignores; `get_cbs_expert_picks` is described as ATS picks (`full` only). The CBS injury source is labelled not implemented.
- `get_injury_report` drops healthy rows (Active / Probable / FP) by default; `include_healthy=true` restores them (#233).
- `bye_check` prefers the schedule's opponent over a caller-supplied one and states the conflict (#235).
- Availability questions (`get_waiver_targets`, `recommend_faab_bid`, handcuff free agents) **refuse** to answer when rosters failed to load or the snapshot is older than 1h; other roster tools carry `stale` / `snapshot_age_seconds` (#235). `get_rosters` no longer serves snapshots older than 24h.
- An implicitly discovered `config.yml` no longer hot-reloads unless `NFL_MCP_CONFIG_HOT_RELOAD=1` (#236).
- `crawl_url` clamps `max_length` to 100–50000 (#236).
- Retries and circuit breakers count only transport errors and 5xx/429; half-open admits a single probe (#236).
- `/health` no longer exposes the database file path (#236).
- Dependencies: `requirements.lock` regenerated (fastmcp 4.0.5, pydantic 2.13.5); Docker and CI install with `--no-deps` + `pip check`; unused `aiosqlite` and `fastapi` dropped (#236).
- README refreshed (#237).

### Fixed

**Injuries & practice**
- Injury reports joined to players by name + team instead of comparing ESPN ids with Sleeper ids (#207).
- Practice reports were rejected by prefetch validation on every cycle (required a `player_id` rows no longer have) (#233).
- A partially fetched injury feed no longer marks missing players Active; a team whose last injured player recovered is now cleared (#233).
- A failed athlete-name fetch no longer caches or stores "Unknown" over the real name (#233).
- Nickname-tolerant matching ("Zach"/"Zachary", "Rob"/"Robert … Jr."), refusing ambiguous teammates (#233).
- Practice notes: two-day notes tied to the right day, forward-looking wording no longer discards past-tense reports, illness is not a rest day, short-week teams keep their report (#233).
- Unknown statuses rank below Questionable; Reserve/Inactive recognised; severity labels for Suspension/PUP/NFI (#233).

**Projections & ROS**
- Byes project as 0 and every status is read the same way (#218).
- An Out starter's volume goes to at most the next three teammates, capped at the 50% share in total — it was handed to *every* lower-ranked teammate (~16 phantom targets for a WR1 out) (#234).
- That inherited volume counts in ROS only for the starter's expected absence, not all season (#234).
- ROS absences count team games (byes don't use them up); IR minimum counts from the recorded IR date; "out for the season opener" isn't season-ending; partial schedules no longer create byes; K/DEF ROS priced per opponent (#234).
- TE/WR bias fixed at the source (opportunity priors, rank buckets) (#230, #231).
- Traded players carry their latest team; past-season usage windows; CBS half-PPR; stale cached NFL state expires after 12h (#234).

**Lineups**
- One slot-eligibility table and an exact optimal lineup for every tool (SUPER_FLEX, WRRB_FLEX, REC_FLEX, IDP) (#216).
- Start/sit answers in the league's scoring and injury state (#209); Vegas prices the game asked about (#213).
- Empty starter slots are filled and graded (an empty FLEX used to grade A); a caller-supplied projection for an Out player is 0; unresolved names in `compare_players_for_slot` return `unresolved` instead of crashing; a locked player without an eligible slot no longer removes the QB slot (#235).

**Waivers, trades & league**
- Waiver/trade projections include injuries; zeros are never a drop or trade verdict (#210); additions scored on the real lineup, FLEX included (#211); only bench players worth less are drop candidates (#217).
- Bye and IR players stay in the ROS roster, so a bye week no longer inflates every claim (#235).
- Waiver re-entry days (ms timestamps), null `matchup_id` pairing, `last_check` advancing after failed fetches, trades giving players the side doesn't own, FAAB weeks-left from the league's playoff start (#235).
- Playoff strength, usage byes, opponent analysis, handcuffs, waiver log, K/DEF, draft and horizon fixes (#229).

**Infrastructure**
- Pooled connections roll back on return; data pruning runs on a clock (#214).
- Fallbacks are never cached or persisted as fresh data (#215).
- Enrichment blocks that silently returned placeholders are wired up (#208).
- Health, breakers, per-host rate limits, config overrides, `crawl_url` size cap (#227); data-source fixes for weather venue/time, team codes, stats, K pool, IR PUP (#228).
- Briefing 40–60s → under 4s (batched weather, concurrent reads) (#225).
- Bulk SQLite writes run off the event loop; one shared DB instance instead of a new pool per call; pool slot leak and config hot-reload race fixed (#236).
- Tests use a temporary DB and cannot reach the network (non-`live`); the suite runs in ~35s (#236).

## [0.8.5] - 2026-09-22

0.8.2 fixed the numbers. This release fixes what the code did with them.

Eleven PRs, and the headline is the worst of them: **start/sit ranked players
by how much was known about them rather than by expected points.** The sort key
was a data-quality score in which the projection carried 15% of the weight,
quantised into four buckets — so an 8-point receiver in a good matchup was
recommended over a 17-point receiver in a bad one, and a star facing a top
defense could never be a must-start. The tool that decides a lineup was
optimising for data coverage.

Two themes run through the rest. **Statuses and codes that meant "will not
play" were read as healthy** — the weekly briefing consulted only Sleeper's
player list and never the multi-source report sitting in the same database, and
neither knew Sleeper's short codes, so 110 players including suspensions
projected at full points. **And several numbers were confident about samples
they did not have** — two games of defense data arriving as a tier, a missing
`season` argument silently halving a projection.

Most of these were found by reading the code during live use rather than by a
failing test, which is why nearly every fix ships with a regression test that
reproduces the wrong answer first.

### Added

- **Every roster tool now reports how old its data is.** `get_weekly_briefing`,
  `get_waiver_targets` and `find_trade_targets` return `data_freshness` (age in
  hours per feed: injuries, athletes, practice status) plus
  `stale_data_warnings` in plain language.

  This is the one place the codebase was not honest about a guess. Vegas lines
  carry `is_fallback`, defense rankings carry `stale`, the scheme table carries
  `as_of` — but a start/sit recommendation built on a day-old injury report
  looked exactly like one built on a fresh one. Found the hard way: gameday
  advice was given against a **32-hour-old** injury feed, noticed only by
  querying `MAX(updated_at)` by hand.

  The thresholds are deliberately tight for injuries (6h) and loose for the
  athlete cache (36h), because designations flip in the last hours before
  kickoff while roster membership does not. A feed with no rows reports
  `age_hours: None` rather than 0 — "never fetched" and "just fetched" must not
  look alike.

- **A backup now inherits volume when the starter ahead of him is out.** The
  projection priced a player off his market rank, so an unavailable teammate
  moved him not at all — `get_handcuff_map` covered this for RBs only, and only
  as a roster note, never in the number.

  Depth comes from the market values (team + `position_rank`), availability from
  the ESPN/CBS report table, and the inherited volume from the out player's own
  recency-weighted trailing volume at a conservative 50% share. It is converted
  at the *backup's* efficiency, not the starter's: inheriting ten targets is
  worth what he does with a target. `starters_out_ahead` and `vacated_volume`
  are reported in the breakdown, so the assumption is visible rather than baked
  into a number.

  The deliberate limit matters more than the feature. A starter who has been out
  **all season** vacates nothing, because the backup's own trailing volume
  already describes him as the starter — boosting there would invent points out
  of an absence. Checked against the case that motivated this: Brock Bowers has
  no 2026 game logs, so Michael Mayer is correctly detected as
  `starters_out_ahead: ["Brock Bowers"]` with `vacated_volume: {}` and an
  unchanged 4.7. A manual override that "corrected" that projection upward in
  live use was wrong, and this feature declines to repeat it.

  Accuracy is untouched where there is no depth data: the backtest still reports
  MAE 5.823 for the opportunity baseline.

- **`get_waiver_targets` reports the league's waiver configuration** as
  `waiver_rules`: priority vs FAAB, daily vs weekly processing, the waiver
  weekday, clear days, and what the configuration does *not* settle.

  It deliberately does **not** return an "instant add vs claim" verdict. That
  was inferred twice in live use and was wrong both times — first by reasoning
  "never dropped, therefore not on waivers, therefore instant" (false under
  weekly waivers, where the whole free-agent pool is locked during the game
  week), then by reading `daily_waivers=1` as instant (also false; the league's
  own app showed the claim processing on the waiver day anyway). Which days
  daily waivers run is encoded in `daily_waivers_days` as a bitmask, and the
  observed processing time matches none of the exposed fields.

  So the output names the bitmask it cannot decode and points at the app, which
  shows the real answer per player. `how_to_confirm` also states that pending
  claims are not exposed by the API at all — their absence from a transaction
  list does not mean none exist, which is the inference that produced a
  confident "you have no claims pending" while two were.

### Changed

- **The README start/sit example now shows what the code decides on.** It read
  *"18.7 projected … ✅ high snap share, smash matchup. Start Nacua with
  confidence"*, which suggested points drove the call while the code ranked on
  confidence. Points do drive it now, so the example states the comparison and
  the margin instead of the vibes.

### Fixed

- **Start/sit ranked players by how much we knew about them, not by expected
  points.** `compare_players_for_slot`, `get_roster_recommendations` and
  `analyze_full_lineup` sorted on `confidence` — a *data-quality* score built
  from 25% matchup, 25% snap share, 20% health, 15% projection and 15% trend,
  with the projection share quantised into four buckets. The only quantity that
  decides a lineup carried 15% of the weight, and the ranking came out inverted:

  ```
  WR1  17.0 pts, tough matchup   -> conf 62.5   ranked 3rd
  WR4   8.0 pts, smash matchup   -> conf 72.8   ranked 1st  <- recommended
  RB1  16.0 pts, questionable    -> conf 59.7   ranked 4th
  RB3   9.0 pts, favorable       -> conf 67.8   ranked 2nd
  ```

  `must_start` additionally required a "smash" or "favorable" matchup, so a star
  facing a top defense could never be one — while the projection engine's own
  backtest had already concluded matchup is worth *nothing* for WRs
  (`_MATCHUP_POS_STRENGTH["WR"] == 0.0`). The ranking layer weighted the same
  signal at 25% and contradicted the model underneath it.
  `get_win_probability_lineup` was doing it correctly all along; the three
  commonly used tools were not.

  All three now rank by projected points, with `confidence` as a tiebreak and
  reported alongside — "how much do we know" is a real question, just not this
  one. `determine_decision` compares points against the position's good-week
  marks, rebased to league scoring, with availability as a hard override and no
  projection yielding `flex` rather than a confident read.

  Three downstream consequences fixed with it: the verdict in
  `compare_players_for_slot` is now a **points gap** scaled to the model's own
  error (below 2.0 it says "coin flip … inside the model's error" instead of
  "Edge to X"); a suggested bench swap must gain at least 2.0 points rather
  than 10 confidence points; and `lineup_grade` grades the *lineup* — the share
  of available points actually started, like Sleeper's own best-manager metric —
  instead of averaging confidence, which used to award an A to a roster of
  well-documented mediocrities. Weak spots are likewise identified by a poor
  projection for the position rather than by thin data coverage.

- **The weekly briefing read only one of the two injury feeds.**
  `_injury_status` took Sleeper's player list; the multi-source ESPN/CBS reports
  sitting in `player_injuries` — with severity and confidence — were never
  consulted. Around kickoff Sleeper is routinely the slower of the two, and
  taking the milder reading is what puts a hurt player in a lineup: on
  2026-09-20 ESPN had Brock Bowers at **doubtful** while Sleeper still said
  **questionable**, so the briefing applied a 0.9 multiplier and recommended
  starting him over a healthy tight end. He did not play.

  Both feeds are now combined and the **more severe** designation wins — erring
  toward the bench is the recoverable direction. The two id spaces are
  unrelated (`player_injuries` carries ESPN athlete ids, `athletes` carries
  Sleeper ids; 12 of 2638 rows collide by accident), so the join goes through
  the normalized name, reusing the same `norm_name` the nflverse lookup uses.

  The response gains `injury_source_conflicts`, naming every player where the
  feeds disagreed and which reading was used — the lineup call made on the
  milder one is exactly the thing worth seeing. `worst_status` treats an
  unrecognised designation as MODERATE rather than best-casing it, so a feed
  change cannot quietly downgrade the whole roster.

- **Sleeper's short injury codes were unrecognised, so suspended players
  projected at full points.** `_injury_mult` and `INJURY_STATUS_SCORES` knew
  `out`/`ir`/`pup`/`suspended`; the player feed actually sends `Sus`, `NA`,
  `DNR` and `COV`. Audited against the live cache: **110 players** carried one
  of those four, every one with multiplier 1.0 and health score 100 — a
  suspended receiver was a startable recommendation, never auto-benched.

  Their meaning was confirmed from the data rather than assumed: `Sus` (10
  players) has `injury_body_part` literally "Suspension"; `NA` (96) is almost
  entirely unrostered players with `active: false`; `DNR` (2) includes an ACL
  case; `COV` (2) is the COVID list. All four mean the player will not take the
  field, so all four now map to unavailable across the projection multiplier,
  the health score and the severity table.

  The deeper fix is the default: an unrecognised *non-empty* status is now
  treated as questionable (0.9) and logged, rather than as healthy. Sleeper only
  populates `injury_status` when something is wrong, so "a designation exists
  that we do not know" is evidence against the player. Defaulting to 1.0 is what
  hid these four for as long as it did; the next new code will degrade safely
  and show up in the logs.

- **Omitting `season`/`week` silently halved the projections.** They are
  optional, and omitting them is the common case — an agent rarely knows the
  current NFL week — but it dropped the projection to the positional-rank
  baseline: six static values per position, so every WR13-24 got the same 12.0.
  Measured on one player for one week: **16.8 points instead of 31.1**. All
  differentiation then came from the matchup tier, which the engine's own
  backtest rates at zero for WRs.

  All four lineup tools now fill them in from `get_current_season_and_week()`
  (which already existed) when either is missing, and report `season`, `week`
  and `week_inferred` so the values used are visible rather than inferred from
  the numbers. A caller-supplied value always wins; a failing state lookup
  degrades to the old behaviour instead of raising.

  The projection's `base_source` is surfaced too: `rank_bucket` means a static
  per-position placeholder rather than a read on that player, which is worth
  seeing on a number presented as a projection.

- **Defense-vs-position rankings were two games of noise presented as a tier.**
  `_fetch_nflverse_rankings` averaged fantasy points allowed over whatever
  weeks existed, ranked 1-32 and assigned a tier — with no shrinkage and no
  blend with the prior season. Early in 2026 that put **Houston at #3 "elite"
  against RBs (12.4/game) and #31 "smash" against WRs (43.0/game) at the same
  time**, off two games. Those tiers feed the RB projection multiplier at full
  weight.

  Two changes, because one alone would not have worked. The reported
  `points_allowed_avg` is now shrunk toward the league mean with six games of
  prior weight, so the figure stops being a two-game artifact (Houston vs RB:
  12.4 observed → 19.0 reported, with `points_allowed_observed` keeping the raw
  number). But tiers are derived from the **rank**, and shrinkage preserves the
  ordering almost exactly — so it would have left every tier untouched. Below
  four games the tier is therefore withheld entirely: everything reports
  `neutral` with `is_provisional: true` and `games_sampled`.

  Neutral is the harmless value — `matchup_multiplier` returns exactly 1.0 for
  it across every position, so an unusable sample now has no effect rather than
  a wrong one. That is also consistent with what the engine's own backtest
  already concluded: matchup is worth nothing for WRs and little elsewhere.

- **A weak FLEX slot matched any bench player, including ineligible ones.**
  `analyze_full_lineup` treated `weak["position"] == "FLEX"` as "anything
  qualifies", so a quarterback, a kicker or a defense could be suggested for a
  flex spot — none of which can legally fill one. `slot_accepts` now mirrors the
  eligibility rules `win_probability` has always enforced, and an unknown slot
  falls back to an exact position match rather than to "anything goes".

- **Players without a position were silently treated as receivers.** Both the
  starter loop (`player.get("position", position)` with a `"WR"` fallback for
  ineligible flex entries) and the bench loop (`player.get("position", "WR")`)
  guessed. A kicker in a flex slot was analysed against WR baselines. A bench
  entry with no position is now skipped with a warning, and a starter whose
  position cannot legally fill its slot is analysed as given and logged rather
  than quietly reassigned.

- **`InjuryAggregator` used outside `async with` failed silently.** Without a
  context manager `self._http_client` is None, so every team fetch raised
  `'NoneType' object has no attribute 'get'` — which the per-team handler logged
  at *debug* level as "ESPN page 1 failed for BUF". That reads like a broken
  upstream payload, and it cost a real debugging session against an ESPN feed
  that turned out to be perfectly intact. All 32 teams then returned nothing and
  the caller got an empty, successful-looking result that was indistinguishable
  from "no injuries in the league".

  Both public entry points now check first and raise a message naming the two
  ways to fix it, plus why the old behaviour was dangerous. Passing
  `http_client=` explicitly remains supported.

- **`get_transactions` now says that pending waiver claims are invisible to it.**
  Sleeper exposes a claim only once it has been *processed*; a claim sitting in a
  manager's queue appears in no API response. The docstring did not mention it,
  and the natural reading of an empty list — "nobody has claims in" — produced a
  confident "you have no claims pending" while two were waiting in the league
  app. There is no public endpoint for pending claims, so this is documentation
  rather than a code fix, with a test asserting the warning stays put.

## [0.8.2] - 2026-09-19

A release about numbers that were confidently wrong. Nothing here crashed or
errored — every entry under *Fixed* produced a plausible-looking figure that
happened not to mean what it said: points on the wrong scale, an uncertainty
band half as wide as reality, a variance nobody had ever measured, a curated
table presented with the confidence of a live fetch.

Three of them are the same mistake at different levels. A hand-picked constant
carrying a number the user reads — the per-reception value, the floor/ceiling
volatility, the weekly scoring spread — was replaced by a measurement, and in
each case the measurement disagreed with the constant. The projection band
covered 36% where it claimed 68%; the win probability called matchups at 96%
that were won 79% of the time.

*Added* closes the two missing thirds of the weekly cycle. `get_weekly_briefing`
already answered "how do I line up"; `get_waiver_targets` and
`find_trade_targets` answer "who do I pick up" and "who do I trade with",
both from the same measurement of which players actually win a starting slot.

### Added

- **`find_trade_targets` — finds the deal instead of grading one.**
  `analyze_trade` evaluates a trade you already have in mind; the harder half of
  the question came first and had no tool. Answering it by hand means reading
  eleven rosters and guessing who is thin where.

  Every one-for-one swap against every other roster is scored by recomputing
  **both** teams' best legal starting lineup before and after it, with the same
  optimizer the weekly briefing uses — so FLEX and SUPERFLEX are filled the way
  the league fills them, and a surplus player who never cracks the lineup
  correctly costs nothing to trade. A proposal survives only if both totals go
  up: a trade the other manager loses is a wish, not a deal. One proposal per
  partner, so the output is a set of conversations to have rather than twenty
  variations on one.

  Deliberately one-for-one, and deliberately weekly: the gains are this week's
  lineup points, not rest-of-season value, which the response says in
  `caveats` and which `analyze_trade` is there to check.

  The roster maths behind it (`slot_counts`, `replacement_levels`,
  `lineup_total`, `surplus_players`) moved into `nfl_mcp/roster_needs.py`, since
  the waiver question and the trade question reduce to the same measurement;
  `get_waiver_targets` now uses that one implementation.

- **`get_waiver_targets` — the waiver question finally has a tool.** The weekly
  cycle is lineup / waivers / trades: `get_weekly_briefing` answered the first
  and `analyze_trade` the third, while the middle one had only adjacent tools.
  `get_trending_players` is league-agnostic and includes players already
  rostered in your league, `recommend_faab_bid` needs you to know the name
  already, and `get_waiver_wire_dashboard` reads the transaction log rather than
  the pool.

  This starts from the pool: every athlete nobody in the league rosters,
  projected for the coming week in the league's own scoring, ranked by the only
  thing that makes a claim worth making — points above the weakest player who
  currently starts for you at that position. Flex seats are spread across the
  positions that can fill them, so the replacement level reflects how deep you
  actually start. Returns drop candidates and thin positions alongside.

  It only considers positions the league *starts*: a league with no kicker slot
  was otherwise told to claim kickers, which scored as a large upgrade precisely
  because there was no kicker to compare against. Without live Vegas lines,
  defenses and kickers are priced off a constant, so they are reported as
  `no_signal` instead of being dressed up as a ranking. When nothing beats your
  starters it says so, rather than ranking players who would all make the lineup
  worse.

- **The weekly briefing scores a matchup in progress instead of guessing at
  it.** `win_probability` used full-slate projections throughout, so points
  already on the board were ignored: live, it read 93% while the roster trailed
  20.3 to 57.82 after a Thursday night in which the opponent's quarterback
  scored 38.82. It now reports **63.6%** for the same matchup.

  A player whose game has kicked off carries his **actual** points and **no
  remaining variance** — which is the part that matters, because a settled
  lead cannot be lost to variance the way a projected one can. His slot leaves
  the optimization, since it can no longer be refilled, and a bench player
  whose game has started is no longer offered. Games in progress blend banked
  points with the untouched share of the projection.

  `nfl_mcp/game_clock.py` derives this from kickoff plus a nominal game length;
  the feeds carry no live clock. That is exact at both ends and approximate
  only during the ~3h window in between — when those lineups are locked anyway.
  An unknown kickoff counts as *not started*, deliberately: keeping a player in
  the optimizer is the recoverable error, freezing a changeable lineup is not.

  `optimize_win_probability` takes a `locked_players` argument for this, and
  optimizes the open slots against a residual target — `P(locked + open > opp)`
  is `P(open > opp - locked)` when the locked share has zero variance.

- **The briefing reports `points_so_far` and `opponent_points_so_far`**, plus
  an explicit `win_probability_basis`. `win_probability` is computed from
  full-slate projections and does **not** subtract points already scored, so a
  lopsided Thursday night reads as a comfortable lead when it is the opposite —
  live, 95.8% while trailing 20.3 to 57.82. Surfacing the actual score makes
  that visible instead of leaving it to be inferred.

- **An uncertainty-calibration eval** (`evals/backtest/calibration.py`, Layer A):
  floor/ceiling coverage plus win-probability calibration (Brier score and a
  reliability table) against real nflverse outcomes, leak-free and walk-forward,
  using the live constants. Win probability has no historical league matchups to
  test against, so matchups are synthesised within a week from a fixed seed.
  Runs in the scheduled evals workflow; offline guards run on every PR.

### Fixed

- **Projections ignored the league's scoring and were always full PPR.**
  `scoring` reached only the FantasyCalc *value* lookup; the points scale was
  hard-wired — `opportunity.py` set `REC = 1.0` and `base_ppg()` was documented
  as "Baseline PPR points/game". Nothing converted, so from week 2 on (the
  opportunity baseline) the projection was byte-identical for `ppr`, `half_ppr`
  and `standard`. A 0.5-PPR league was quoted full-PPR numbers: a receiver on
  9 targets / 6 receptions / 70 yards projected **14.6** where he is worth
  **≈11.6**.

  Worse than the points: it removed the ordering half PPR exists to create. A
  volume receiver outranked a runner in every format, which is exactly the FLEX
  call the setting is supposed to flip.

  Both baselines are now rebased to the league's per-reception value — the
  opportunity model takes `ppr` through to the reception weight *and* its
  per-target prior (rebased by position catch rate), and the rank buckets are
  scaled by the share of a full-PPR baseline that is reception bonus.
  `get_weekly_briefing` reads the exact value out of the league's own
  `scoring_settings` rather than rounding it to a three-way label, so a 0.6-PPR
  league is no longer projected as 0.5. `get_opportunity_projections` takes a
  `scoring` argument, and every projection response now reports the `scoring`
  and `ppr` it used.

- **The start/sit tools answered in full PPR off the weaker baseline.**
  `lineup_optimizer_tools` was the only place in the codebase that called the
  projection engine with no `scoring`, `season` or `week`. Everything else
  threads them, so after the scoring fix two tools in the same server disagreed
  about the same player: `get_start_sit_recommendation` said **17.7** where
  `get_weekly_briefing` said **14.9** for a 0.5-PPR league — a 19% gap, with
  start/sit on the wrong side of it.

  `week` made this hard to notice. `get_roster_recommendations` and
  `analyze_full_lineup` accepted it, validated it, echoed it back in the
  response — and never passed it to `analyze_player`, so the opportunity
  baseline (the better model, per the backtest) could not engage. The docstrings
  said "Optional NFL week number", which reads like it does something.

  All four tools (`get_start_sit_recommendation`, `get_roster_recommendations`,
  `compare_players_for_slot`, `analyze_full_lineup`) now take `scoring`,
  `season` and `week` and thread them through. Two follow-on repairs: the
  per-position "good game" marks were full-PPR constants applied to a
  now-format-dependent scale, which demoted every pass catcher in a half-PPR
  league by a confidence step, and are rebased the same way `base_ppg` is; and
  the single-player response dropped `floor`/`ceiling` entirely, leaving only a
  points string — so the calibrated band was invisible exactly where a start/sit
  call needs it.

- **Floor, ceiling and win probability claimed more certainty than they had.**
  `floor/ceiling = mean ± volatility·mean` is a ±1σ band under the Normal the
  lineup optimizer assumes, so reality should land inside 68.3% of the time.
  Measured over 2023–24 (n≈5.2k player-weeks) it landed inside **35.9%**, and
  the stated floor was breached **35.5%** of the time rather than 16% — the
  floor was not a floor. The win probability inherited it: matchups called 96%
  were won 79% of the time (Brier 0.2348 against a 0.2498 base-rate baseline).

  `_VOLATILITY` is now set per position to the width that actually covers 68.3%
  (QB 0.22→0.54, RB 0.30→0.65, WR 0.38→0.72, TE 0.40→0.74; K/DST carry the
  overall ≈2× correction, since they are not in the sample). Re-measured:
  coverage **68.5%**, tails 14.6% / 16.9%, Brier **0.2137**, and the best sd
  scale moves from 2.0 to 1.25 — i.e. about right. Accuracy is untouched (MAE
  5.823); what changed is that the uncertainty is now honest.

- **`get_scheme_classification` asserted a hand-maintained table as current
  fact.** Schemes were keyed by *team*, with no date and no fallback marker —
  the one place in this codebase that presented curated data with the
  confidence of a live fetch. Roughly a quarter of the league changes
  coordinator every offseason, so the table silently became last regime's
  answer: it still had Baltimore on the Roman-era power-run offense and Detroit
  on "McVay Offense" long after those staffs moved on.

  A scheme belongs to the play-caller, not the franchise, so it is now keyed by
  **coach** and the coach is resolved live through `get_coaching_staff`
  (coordinator first, then head coach). A staff change is picked up
  automatically, without editing a table every January. Checked live against
  Baltimore, whose current head coach the old table had never heard of.

  When no scheme is on file for the resolved coach it falls back to the team
  table — and says so, per side: `source: "team_table"`, `is_fallback: true`,
  `as_of`, and a warning naming the coach it could not match. `get_coaching_tree`
  likewise carries `as_of` and now states that lineage is *history*, not current
  employment, and that `found: false` means "not in this curated list of six
  major lineages" rather than "this coach has no lineage".

- **Playoff odds gave every team the same scoring spread.** `score_sd = 25.0`
  was hard-coded for the whole league, and that constant is what decides how
  often the weaker team wins — so a boom/bust roster and a metronome at equal
  points-per-game came out with identical odds. The means were computed from
  real results; only the variance was assumed.

  Each team's spread is now measured from its own played weeks and shrunk toward
  the league's pooled spread (about four games of league-average evidence mixed
  in), so a two-week sample cannot claim a roster is steady. The pooling is done
  around each *team's* mean rather than the league's, which keeps it a measure of
  week-to-week volatility rather than of how unequal the league is. `score_sd`
  survives as an explicit override.

  Every team's `score_sd` and `games_scored` are reported alongside its
  probability, plus `score_sd_source` (`measured` / `default` / `caller`), so a
  surprising number can be traced to the spread behind it and a thin sample is
  visible as one. Early in a season this correctly reports `default`.

- **Two injury queries filtered *after* the row limit and silently lost data.**
  `get_injury_trends(direction="worse")` fetched the newest N rows and then kept
  the downgrades, so a window that opens with a bulk feed backfill returned
  nothing — real: 3241 first sightings landed in a single day, against a limit
  capped at 500. The weekly briefing had the same shape, pulling 500 league-wide
  changes before narrowing to one roster's ~15 players. Both filters now run in
  SQL, with `LIMIT` applied last; `get_injury_status_changes` takes `player_ids`
  and `direction` (with the severity vocabulary passed in, so the database layer
  does not acquire an opinion about injuries).

- **`get_weekly_briefing` recommended starting a player who is out injured.**
  The briefing filtered Sleeper's `reserve` list, but a hurt player parked on
  the *active* roster — the normal state when the single IR slot is already
  occupied — was passed to the projection with no injury information at all.
  `_injury_mult` maps `IR`/`Out`/`PUP`/`Suspended` to `0.0` and would have
  zeroed him, but it never saw the status. Seen live: a receiver on IR with an
  ankle sprain won a FLEX slot. The status now travels with the player.

## [0.8.1] - 2026-09-17

A defect-hunting release. Every entry under *Fixed* is a bug that produced
plausible-looking output rather than an error — wrong implied totals, empty
handcuff maps, lineups containing players who cannot be started. Several were
found only because a previous fix made the next layer's silence visible.

Three shapes recur, and each now has a structural guard rather than a
one-off patch: a mapping duplicated until the copies drifted, a `.get(k, {})`
default that does not cover an explicit `null`, and an exception handler that
skips an item without logging.

### Added
- **`get_weekly_briefing` — the whole "how should I line up this week" question
  in one call.** Answering it previously meant chaining six calls and joining
  the results by hand: rosters, matchups, league settings, schedule, weather,
  trailing usage, projections, then the optimizer. That join is exactly where
  week boundaries and team-code variants slip in — both bugs fixed earlier in
  this release were found while doing it manually.

  The tool reads league scoring and starting slots from Sleeper rather than
  assuming them (a half-PPR league was otherwise given full-PPR advice),
  resolves opponents from the cached schedule rather than the odds feed, and
  returns the *named changes* worth making instead of a lineup to diff by eye.
  It also reports the roster's injury transitions from the last seven days,
  using the `injury_history` timeline added earlier in this release.

  Team defenses are listed under `not_projected` rather than counted as zero:
  there is no DST projection model yet, and a nameless 0-point candidate would
  quietly drag every lineup total down.

  Accepts `roster_id` or `user_id`; passing neither is refused rather than
  guessed.
- **`get_weekly_briefing` reports `vegas_active`.** A transient odds-API
  failure silently degrades defenses and kickers to their constant and flattens
  every game-script signal. The flag makes that visible instead of leaving it
  to be inferred from suspiciously round numbers.
- **Defenses and kickers are projected instead of returning a constant.**
  `base_ppg` gave every DST 7.0 and every kicker 8.0 regardless of opponent,
  and the generic path then scaled the defense by *its own* team's implied
  total — so a defense on a high-scoring team was rewarded, which has the
  causality backwards. A defense scores when the **opponent** does not.

  `defense_base()` prices a DST off the opponent's implied total (11.0 against
  a team implied at 16 or less, down to 3.5 against 28+), and `kicker_base()`
  off the kicker's own team total with a deliberate flattening at the top,
  since a team expected to score 30 trades field goals for touchdowns. Both
  fall back to the previous constant when Vegas lines are unavailable rather
  than inventing a number, and the projection now reports
  `opponent_implied_total` alongside the team's own.

  This closes the last structural gap in the model: lineup totals were
  understated by roughly 8–10 points per team, and `get_win_probability_lineup`
  could only compare 9 of 10 slots. `get_weekly_briefing` now returns a
  complete lineup with an empty `not_projected`.

  Measured on week 2: SF (facing a team implied at 16.0) projects 11.0 while
  TEN (facing 23.2) projects 6.5 — a 4.5-point spread where the old code
  returned 7.0 for both.

### Changed
- **The injury prefetch now delegates to `injury_service` instead of carrying
  its own copy of the ESPN crawl.** `sleeper_enrichment._fetch_injuries` walked
  32 teams and every injury detail sequentially; `injury_service` has done the
  same work concurrently for a while, with semaphores over both teams and
  injury details, an athlete-name cache, ETag/If-Modified-Since handling and a
  CBS merge on top. Measured against the live API, the duplicate needed **589s
  for 1600 single-source records** where the service needs **44s for 1906
  multi-source ones**. A full prefetch cycle drops from 418s to **47s**, which
  matters against a 900s interval that also has to fit schedules, snaps, usage
  and practice reports.

  This removes 169 lines and, more to the point, the second implementation:
  having two copies of one crawl is what allowed the v0.8.0 athlete-id bug to
  sit undetected in the unused one while the maintained one stayed correct. The
  end-to-end regression test moved with the parsing, onto `injury_service`.

  `_fetch_injuries` keeps its name, signature and return shape, so both callers
  (the prefetch loop and `_fetch_practice_reports`, which derives practice
  status from the same feed) are unaffected. It passes no `db`, because the
  callers own persistence — letting the service cache too would double-write.
- **One canonical team mapping, applied at the source.** Sleeper's athlete rows
  say `WAS` and `OAK` where the odds feed and ESPN say `WSH` and `LV`, and
  nflverse says `LA` for the Rams. Three separate normalizers existed —
  `VegasLinesAnalyzer._normalize_team`, `matchup_tools._NFLVERSE_TEAM_FIX` and
  `MatchupAnalyzer._normalize_team_name` — and the `athletes` table was covered
  by none of them. That is not a cosmetic inconsistency: an unnormalized code
  does not raise, it simply fails to join, which is how a healthy quarterback
  showed up as being on a bye.

  `nfl_mcp/teams.py` now owns `CANONICAL_TEAMS`, `TEAM_ALIASES` and
  `normalize_team()`; the existing normalizers delegate to it, and both athlete
  writers canonicalize `team_id` on insert so the stored data is consistent
  rather than only the readers that remember to convert. After one
  `fetch_athletes`, 84 `WAS` rows and 1 `OAK` row became `WSH` and `LV`.

  Ambiguous partial names are now refused instead of guessed: "New York"
  matches two teams, and the previous implementation returned whichever came
  first in dict order.

### Fixed
- **Vegas lines mixed two weeks, so half the league resolved to the wrong
  game.** The sportsbook publishes the next slate mid-week, and
  `fetch_current_lines` indexed each team with a plain assignment
  (`lines[home_team] = ...`), so whichever game came last in the feed won.
  Measured live in week 2: **15 of 32 teams resolved to their week-3 game**,
  with implied totals off by up to 3.4 points and the matchup tier computed
  against an entirely different opponent.

  This was not cosmetic. `projections.py` reads this index through
  `get_game_lines()`, so `project_player`, `project_players`,
  `get_game_environment`, `analyze_roster_vegas`, `get_stack_opportunities` and
  everything downstream — start/sit, win probability, the draft board — were
  quietly scoring players against the wrong game. Nothing errored; the numbers
  simply looked plausible. It also worsened as the week progressed, being
  correct only before the book posted the following week.

  Games are now sorted by kickoff and the per-team index keeps the *earliest*
  upcoming game via `setdefault`, which is what every consumer means by "that
  team's game". Each game additionally carries the NFL `week`, resolved from
  the cached schedule (`get_kickoff_week_index`), and `get_vegas_lines` accepts
  a `week` filter. Games whose week cannot be resolved are kept rather than
  dropped, so a cold schedule cache degrades to the old behaviour instead of
  returning an empty slate.
- **`get_weekly_briefing` reported a team defense as a lineup change every
  week, even when it was already starting.** Current starters were resolved via
  `full_name`, which is empty for defenses, while the candidate side named them
  after their team code — so the two sides of the comparison never matched.
  Both now use the same resolution. Caught against a live roster where the
  defense was correctly in the lineup and still appeared under `changes`.
- **The Vegas lookup in `projections` swallowed every exception silently.** A
  payload-shape change would have sent every player to the neutral fallback
  with no trace in the logs — the same failure mode that hid the injury fetcher
  returning zero records for months. It logs a warning now.
- **A fourth hand-rolled team normalizer in `get_matchup_difficulty`** handled
  only `WAS` and `JAC`; `LA`, `STL`, `OAK`, `SD` and every full name fell
  through to a neutral matchup tier. It now calls `normalize_team`.
- **`get_coaching_staff` and `get_scheme_classification` failed for
  Washington.** Both lookup tables were keyed on `WAS` while the rest of the
  codebase emits the canonical `WSH`, so `get_coaching_staff("WSH")` sent
  the literal string to ESPN as a numeric team id and got HTTP 400, and the
  scheme lookup reported "not found". Both tables are canonical now and both
  entry points normalize their input.
- **Projections priced home-team players off the *opponent's* implied total
  when the caller used a non-canonical team code.** `get_game_lines`
  normalizes its lookup but returns the canonical spelling, so
  `game["home_team"] == team` failed whenever a caller passed Sleeper's
  `WAS`/`JAC` or nflverse's `LA` — and the code then read the away side.
  Reproduced live: `LA` yielded an implied total of 20.4 where `LAR` gave 27.5
  for the same player in the same game, with `vegas_active: true` reported
  either way. The comparison is now canonical on both sides.
- **`get_handcuff_map` never found a handcuff for anyone.** It matched the
  starter's name against each depth-chart row's `position` field — but
  `get_depth_chart` returns `{"position": "RB", "players": [starter,
  backup, ...]}`, where `position` is a position *label*. A label can never
  equal a player name, so the lookup always fell through to the
  "you_roster_a_backup" branch and reported no handcuff and
  `0 securable free-agent handcuffs` — for every roster, every time.

  The producer had moved to this shape while the consumer kept reading the
  older one (row keyed by starter name, `players` holding only backups). Both
  shapes are now handled, with the current one first. On a live roster the tool
  went from 0 findings to correctly mapping four running backs and surfacing
  two free handcuffs.
- **`get_weekly_briefing` could recommend starting a player on IR.** Reserve
  and taxi players were treated as ordinary lineup candidates, so whenever one
  out-projected a healthy bench player the tool proposed a lineup the league
  will not accept. Seen live: an IR running back (thumb surgery) placed in a
  FLEX slot. They are now excluded from the candidate pool and reported under a
  separate `reserve` key — they are on the roster deliberately, not a gap.
- **Three silent `except: continue` handlers in `sleeper_strategy`** dropped a
  team from the bye-week and playoff-schedule scans with no log line, so a
  total upstream outage returned an empty result that still reported success —
  the same failure mode that let the injury fetcher return zero records for
  months. They log a warning naming the team now. A test asserts structurally
  that neither module regains a handler whose body is only `pass`/`continue`.
- **`get_playoff_odds` could lose every team name at once.**
  `u.get("metadata", {}).get("team_name")` raises on Sleeper's explicit
  `"metadata": null` — the `{}` default covers a missing key, not a null. A
  single such user aborted the whole comprehension, and the surrounding bare
  `except: pass` hid it completely, so every team silently degraded to
  "Roster 1", "Roster 2". Guarded with `or {}`, and the handler now logs.
- **The draft board's handcuff bonus never fired.** `_handcuff_index` tested
  `if starter not in names` — a raw string compare between Sleeper draft
  metadata (`"James Cook"`) and an ESPN depth chart (`"James Cook III"`). Every
  player with a suffix, accent or punctuation failed the test and was skipped
  with no log line, so the index came back mostly empty, the `1.30` handcuff
  multiplier never applied and `handcuff_for` was always `None`. The asymmetry
  was the tell: `_norm_name` was applied to the backup but not to the starter.
  Both sides are normalized now, and an unresolvable starter is logged.
- **Dead starter-weighting in `analyze_trade`.** `_calculate_positional_needs`
  built a `starter_counts` map and then evaluated `starter_counts.get(pos, 0)`
  as a bare expression statement — computed, discarded, never read. Removed
  rather than wired up: weighting need by who currently starts would change
  trade recommendations, which is a feature decision rather than a fix.
- **Roster-strength calculations counted players who cannot play.**
  `players_enriched` mirrors `players`, which includes reserve (IR) and taxi.
  Three tools read it as if every entry were available:
  `recommend_faab_bid` derived your replacement value from it, so a stashed
  RB1 counted as a live starter, collapsed the computed upgrade to zero and
  emitted *"You're already strong at RB — this is depth, not an upgrade"* for
  exactly the roster that needs the replacement; `analyze_trade`'s positional
  need scoring counted IR bodies as depth; and `analyze_opponent` read an
  opponent with two backs on IR as deep at the position. A shared
  `sleeper_tools.active_enriched()` now filters them. Availability questions
  ("is he rostered") deliberately keep reading `players`, where an IR player
  *is* taken.

### Documentation
- **`AGENT.md` now documents all 78 tools.** It described 44 across seven
  categories while the server had grown to 78, so every newer family — draft,
  projections, lineup optimization, matchup/schedule/weather, Vegas, injuries,
  FAAB/handcuffs, CBS — was missing entirely, including tools an agent has no
  other narrative reference for. The nine new sections are **generated from the
  live signatures and docstrings** rather than written by hand, so parameter
  lists and defaults cannot drift from the code the way the old ones did.

  Also fixes counts that had gone stale (the Sleeper category claimed 18 tools
  and listed 17) and a duplicated section number (two sections numbered 3).
  Both documents now state **79**, counting `get_weekly_briefing` added in this
  release and `get_league_leaders` behind the `league_leaders` feature flag —
  which is why a naive count of the registry returns 78.

## [0.8.0] - 2026-09-16

The weekly-usage pipeline never actually ran. Four independent defects, each
enough on its own to lose the data, kept `player_usage_stats`,
`player_week_stats` and `injury_history` empty for the whole season while the
server reported itself healthy. This release fixes all four, activates the
injury timeline that shipped dormant in v11, and adds a tool to read it.

### Added
- **`injury_history` is now written, and readable through the new
  `get_injury_trends` tool.** The table and its `add_injury_history()` /
  `get_injury_history()` helpers shipped in migration v11 but nothing ever
  called the writer: 0 rows against 2621 in `player_injuries`.
  `upsert_injuries` now records a row on a player's first sighting and on every
  later status or body-part change — **only** on a change, because the prefetch
  loop re-sends the identical feed every 15 minutes and copying it each cycle
  would bury the timeline in duplicates.

  `get_injury_trends` reads that timeline rather than the current snapshot, so
  it answers "what moved since I last looked" instead of "who is hurt", which
  the existing tools already cover. Each change carries its `previous_status`,
  a `direction` (`worse` / `better` / `lateral` / `new`) and a `severity_delta`
  derived from the existing `STATUS_SEVERITY` scale, filterable by window, team
  and direction. A same-severity relabel (a changed body part on an unchanged
  status) counts as `lateral`, not as a move in either direction.
- **`scripts/backfill_usage.py`** for the weeks the prefetch loop cannot reach.
  Each cycle only fetches `week - 1`, so a server started mid-season never
  acquires the earlier weeks. The script walks a week range and upserts both
  tables from the same free Sleeper endpoint; re-running is safe.

### Fixed
- **The prefetch loop never ran from a `.env`-only config**, so
  `player_usage_stats` and `player_week_stats` stayed empty for the whole
  season. `server.py` imports the tool registry — and through it
  `sleeper_enrichment` — *before* it loads `.env`, so the module-level
  `ADVANCED_ENRICH_ENABLED = os.getenv(...)` was evaluated against an empty
  environment. `/health` read the variable live and cheerfully reported
  `advanced_enrich_enabled: true` while the loop read the stale constant and
  logged `Prefetch disabled`, which made the symptom hard to trust. The flag is
  now resolved lazily via `advanced_enrich_enabled()`; the module attribute
  still wins when set, so existing `monkeypatch.setattr` overrides keep working.
- **The injury prefetch returned zero records for every team.**
  `_fetch_injuries` extracted the ESPN athlete id with `r'/athletes/(\d+)/'`,
  which requires a trailing slash. The injury payload's `athlete.$ref` ends *at*
  the id followed by a query string
  (`.../athletes/4684527?lang=en&region=us`), so the pattern never matched and
  every record hit a `continue`. The loop spent ~7 minutes and 1919 HTTP
  requests per cycle producing nothing, and because that `continue` logged
  nothing the failure was invisible even at DEBUG — the cycle summary just read
  `Injuries: 0 rows`.

  `injury_service` already had the correct pattern, which is precisely why the
  on-demand path kept working while the prefetch silently did not. Both now
  share `injury_service.extract_athlete_id()` so the two cannot drift apart
  again, the unresolvable-id branch logs a warning instead of skipping
  silently, and athlete display names are cached across teams. Verified against
  the live API: **1600 records** where the previous implementation returned 0.
- **`get_waiver_log` crashed on any league with activity**, taking
  `get_waiver_wire_dashboard` down with it. Sleeper sends `"adds": null` for a
  pure drop rather than omitting the key, so `transaction.get('adds', {})`
  returned `None` — the default only applies to a *missing* key — and `.keys()`
  raised `'NoneType' object has no attribute 'keys'`. In one real 12-team
  league, 1 of 11 week-1 transactions had `adds: null` and 5 had `drops: null`.
  The dashboard surfaced it as `http_error`, and without a `round` argument it
  returned an empty log with `success: true`, so the failure read as "no waiver
  activity" rather than an error. All eight add/drop accesses are now guarded.
- **`air_yards` was always NULL.** The usage parser probed `rec_air_yds`
  (plural) and `air_yards`; Sleeper ships `rec_air_yd`. 249 of 343 week-1 rows
  carry the field, and none of them were being read. Both legacy spellings are
  still accepted.
- **`snap_pct` was always NULL in `player_week_stats`.** Sleeper publishes no
  percentage field, so the snaps parser stored nothing and the response
  validator warned `Low snap_pct coverage: 0.0%` on every fetch. It is now
  derived from `off_snp / tm_off_snp` — the same calculation the usage fetcher
  already did — which is a measured value rather than the depth-chart guess
  from `_estimate_snap_pct`. Field probing moved to a `_first_present()` helper
  so a legitimate `0` survives, which plain `or` chaining discarded.
- **The scheduled Evals workflow failed every Tuesday** with
  `Unknown config option: asyncio_mode` (exit 4). The metric-test step installed
  bare `pytest`, but `pyproject.toml` sets `asyncio_mode = "auto"`, which only
  parses with `pytest-asyncio` present. Because Evals is scheduled and
  non-blocking, nobody saw it.

### Documentation
- `README.md` now covers all 77 tools; four were missing
  (`get_handcuff_map`, `get_injury_trends`, `get_opportunity_projections`,
  `get_win_probability_lineup`). The claim that AGENT.md carries every tool's
  full parameter reference was inaccurate — 35 of 77 are absent — and now points
  at the self-describing MCP schemas instead.
- `AGENT.md` documented prefetch as "set `NFL_MCP_PREFETCH=1`". Both that flag
  **and** `NFL_MCP_ADVANCED_ENRICH=1` are required; with only the first the loop
  starts and immediately returns. This is what kept the tables empty in
  practice, so it is a fix in its own right.

## [0.7.7] - 2026-09-13

### Added
- **Draft picks are now priced on injury, playoff schedule and handcuff status**
  (`recommend_draft_pick`). Ranking was purely positional, so a player on IR and
  a healthy one at the same ADP were indistinguishable on the clock. Four
  signals feed the valuation: injury multipliers for statuses that actually cost
  games (Out `.35`, IR `.30`, PUP `.45`, Suspended `.50`, Doubtful `.65`), a
  playoff-ease tilt that breaks ties on the week 15–17 schedule, a handcuff
  index flagging the backup to a RB already rostered, and unrankable-gap
  detection for positions with no viable target left before the next pick.

  `Questionable` deliberately scores `1.0`. In this feed it is a news channel,
  not a severity grade: a live preseason board tagged Mahomes ("on track to
  start Week 1"), Kraft ("expected to be full go"), Jeanty and a planned
  McCaffrey rest day all at identical `severity 2` / `confidence 65`, two of
  them mislabelled `Knee - ACL`. Discounting on that would push first-round
  talent down the board for nothing, so the note is surfaced to the drafter
  instead. Name matching normalises accents, suffixes and punctuation because
  the injury feed keys on ESPN ids while the value layer keys on Sleeper ids.
- **`.env` is loaded automatically** so `ODDS_API_KEY` no longer has to be
  exported by hand. Without it a local run silently fell back to a
  positional-rank prior with no game script at all (`vegas_active: false`).
  The loader is dependency-free, runs before the module-level `getenv` calls,
  resolves relative to the repo root rather than the cwd, and **never
  overwrites an already-set variable** — container and CI values still win.
  `.env.example` documents the variables; `.env` stays gitignored.

### Fixed
- **Vegas tools treated in-play lines as forecasts.** A sportsbook switches to
  in-play pricing at kickoff, where the total includes points *already on the
  board*. Week 1 surfaced a live CHI@CAR at a total of **79.5** and BAL@IND at a
  spread of **17.6**, and `get_stack_opportunities` duly ranked those halftime
  scores as the week's best shootouts. `fetch_current_lines` now skips started
  games by default; `include_live=True` keeps them, flagged with `is_live`.
  Excluded teams fall through to the existing neutral `is_fallback` defaults, so
  a live game reads as "no usable line" instead of a bogus total. An
  `include_live` result bypasses the cache in both directions — an in-play
  snapshot is valid for seconds, not the 2h TTL. Unparseable timestamps count as
  not-started so an upstream format change degrades to the previous behaviour
  rather than silently dropping every game.
- **Server host/port are configurable and a busy port fails loudly**
  (`NFL_MCP_HOST` / `NFL_MCP_PORT`). A local run alongside a containerised
  instance silently lost the bind race; the port is now probed up front and the
  process exits with a message naming the occupied address.
- **`get_cbs_projections` returned zero projections for every position.** Three
  compounding breaks, all reproduced against the live CBS page (the projections
  sibling of the 0.7.6 `get_cbs_expert_picks` rewrite):
  - The table selector matched `stats|data|projections`, but CBS renders the
    grid as `TableBase-table` — so no table was ever found and the tool reported
    `success: true` with an empty list. Now matches `TableBase` and falls back to
    the page's only table, so a further rename degrades visibly instead of
    silently.
  - CBS uses a **two-row `thead`** (group spans `Rushing`/`Receiving`/`Misc`
    above the real column labels). Flattening both misaligned every column, so
    values would have been labelled `Rushing` instead of `Games Played`. Only
    the last header row is used now, with CBS's concatenated abbreviation
    stripped (`ydsRushing Yards` → `Rushing Yards`, keeping rushing and
    receiving yards distinct).
  - The first body cell leads with a **text-less logo anchor**, so `find('a')`
    yielded an empty name and every row was dropped — this alone silently
    discarded all 32 DST rows. The first *labelled* anchor is used now.

  Live result: RB 100, QB 69, WR 100, TE 100, K 33, DST 32.

### Changed
- **`get_cbs_projections` now labels its granularity honestly.** CBS serves
  identical full-season numbers for `/1/`, `/2/` and `/restofseason/` — the week
  segment is ignored server-side. The payload carries `period: "season"`,
  `week_honoured: false` and an explanatory `note`; `week` is still validated
  and echoed back. Season totals must not be read as week-level projections.

## [0.7.6] - 2026-08-07

### Fixed
The two deeper audit follow-ups (deferred from the 0.7.5 batches):
- **`get_league_leaders` now returns actual leaders.** ESPN's `leaders` endpoint
  returns a *flat* list of leader entries (each with an `athlete` `$ref`), but the
  parser treated each entry as a *group* and expanded it to `[]` — so even
  completed seasons came back empty. It now uses the entries directly (deref
  athlete/team, ordered rank), e.g. 2024 passing → Burrow / Goff / Mayfield.
- **`get_cbs_expert_picks` is parsed properly.** Rewrote the scraper against the
  `TableExpertPicks` layout: clean expert names from the header row, per-game
  `picks` keyed by expert, extracted `away_team`/`home_team`, and
  whitespace-collapsed text — instead of concatenated blobs like
  `"FINALNBCDAL7-9-120PHI…"` and duplicated experts.

## [0.7.5] - 2026-08-07

### Fixed
High-severity data-quality bugs found by the multi-agent tool audit (all
reproduced against live ESPN data):
- **`get_team_schedule` returned only the 3-game preseason slate.** The URL
  omitted `seasontype`, so ESPN defaulted to preseason before the season starts.
  Now requests `&seasontype=2` → the full 17-game regular season (and its bye gap),
  which also fixes the downstream bye/SoS/matchup previews.
- **`get_team_player_stats` always returned 0 players.** The URL carried a dead
  `/types/{season_type}/` segment (404 for every season, masked as
  `success=True, count=0`). Uses the season roster endpoint and dereferences the
  athlete `$ref`s → real players (id/name/position/jersey).
- **`get_nfl_standings` returned 4 placeholder rows with fabricated context.** The
  Core API endpoint only exposes standings-TYPE group refs, not teams. Switched to
  the site standings endpoint and parses `children[].standings.entries` → all 32
  teams with real records; preseason (0-0) no longer fabricates a motivation level.
- **`get_depth_chart` put player names in the `position` field.** ESPN renders
  each unit as a *pair* of tables (position labels + player grid); the parser now
  joins them, skips the `Starter` header, strips glued injury tags, and spaces the
  team name (`San Francisco 49ers`).
- **`get_high_confidence_injuries` was always empty.** Every ESPN injury got a
  flat confidence of 60, unreachable by the default `min_confidence=70`. Confidence
  is now graded by status certainty (Out/IR/Doubtful=90, Questionable=65, …), so
  the threshold surfaces the genuinely high-confidence injuries.
- **`get_league_leaders` was mis-wired.** The registry wrapper returned an
  undocumented shape, rejected the documented `passing`/`rushing` labels, and
  passed `limit` positionally into `season`. It now maps friendly labels to the
  short tokens, calls the underlying by keyword, applies `limit`, and returns the
  documented `{leaders, stat_type, count, season}` shape. (Note: ESPN's leaders
  endpoint itself yields no data in the preseason.)

Medium-severity fixes from the same audit:
- **`get_defense_rankings` (and the SoS/streaming/matchup tools it feeds) used a
  renamed nflverse asset URL** (`player_stats_*` → 404), so they collapsed to
  neutral placeholders even when real data existed. Updated to
  `stats_player/stats_player_week_{season}.csv` → real defense data again (e.g.
  2025 toughest QB defenses MIN/LAC/HOU).
- **`get_rosters` fabricated phantom "healthy" players** for Sleeper's empty-slot
  sentinel id `"0"` (9 per roster). The sentinel is now filtered before enrichment.
- **`project_player` over-credited confidence and hid the Vegas fallback.** It
  always passed an all-`None` usage dict (truthy → +15 confidence), reporting
  85/high vs `project_players`' 70/medium for identical input; confidence now
  requires a real usage signal. It also now surfaces `vegas_active` so a neutral
  Vegas placeholder isn't mistaken for a live implied total.
- **`get_playoff_preparation_plan` hard-coded a 4-week playoff** (`championship_week
  = start+3`); corrected to the standard 3-week span (`start+2`).
- **`get_injury_report` / `get_gameday_inactives` leaked the raw status enum**
  (`INJURY_STATUS_ACTIVE`) as `injury_type`; now uses the body part / readable
  description.
- **`get_stack_opportunities` gave no fallback disclaimer** when `ODDS_API_KEY`
  was unset (unlike `get_vegas_lines`); it now says so instead of reporting a bare
  "no high-total games".

The deeper medium-severity findings (logic derivation, not surgical fixes):
- **Bye weeks are now derived from the schedule gap.** `get_team_schedule` returns
  a `bye_week` (the one regular-season week 1-18 with no game — ESPN encodes a bye
  as a *missing* week, not a game row). `get_season_bye_week_coordination` and
  `get_strategic_matchup_preview` read it instead of matching a `"BYE WEEK"` string
  that was never emitted, so the bye calendar is populated again.
- **`get_playoff_odds` no longer invents odds with no schedule.** With
  `games_remaining == 0` (preseason / schedule unavailable) it returned a
  deterministic 100/0 split by roster id and a hard-coded `mean_ppg=100`; it now
  returns `computable: false` with an explanation.
- **`get_playoff_preparation_plan` stops fabricating a roster grade.** The
  readiness score reflects only preparation *timing*, so `roster_depth` /
  `schedule_strength` / `bye_week_planning` are now labelled "Not assessed" (with
  pointers to the tools that do assess them) instead of grading an empty pre-draft
  roster "Good".
- **`recommend_faab_bid` reframes non-FAAB leagues.** In a waiver-priority league
  the message now says to use a priority claim rather than "Bid ~75%".
- **`get_game_environment` returns its documented `game` field** (was missing →
  `KeyError` on `result['game']`).

Low-severity consistency/schema polish from the audit:
- **`get_teams` now returns team logos.** ESPN exposes images under `logos` (a
  list), not `logo`, so the field was empty for all 32 teams.
- **`get_draft_board` / `recommend_draft_pick` / `simulate_draft` echo the
  effective `ppr`.** The `format` block now includes the resolved `ppr` value, so
  an unrecognized `scoring` label (which maps to full PPR) is transparent.
- **`get_player_values` reports `updated_at` for fresh data** (fell back to the
  DB snapshot time, which is null on a fresh fetch → now uses `fetched_at`).
- **`analyze_roster_vegas` surfaces the Vegas fallback at the top level** (an
  `is_fallback` flag + a message note) instead of only per-entry.
- **`analyze_opponent` no longer rates an empty roster "100% vulnerable."** A
  pre-draft/empty opponent roster returns `no_data: true` (`vulnerability_score:
  null`) instead of fabricating "critical" weaknesses at every position.
- **`analyze_trade` resolves off-roster players' real identity.** A traded player
  not on the given roster is backfilled with the name/position from the value list
  (was `"Unknown (4034)"` despite a resolved value) and flagged in `warnings`.

## [0.7.2] - 2026-08-07

### Fixed
- **Scoring format is now normalized — `half_ppr` no longer silently means full
  PPR.** `scoring_to_ppr` only recognized `half-ppr` (hyphen); Sleeper's own
  `half_ppr` (underscore) and other spellings fell through to full PPR (1.0),
  so a half-PPR league silently got full-PPR values in `get_draft_board`,
  `get_player_value(s)`, `simulate_draft`, `recommend_draft_pick`, etc. It now
  normalizes separators/case and accepts `half_ppr`/`halfppr`/`HALF PPR`/`std`/
  `none`/raw numbers.
- **`get_defense_rankings` no longer emits a fake ranking in the preseason.** The
  neutral fallback (used when nflverse data isn't published yet) ranked teams
  `1..32` in **alphabetical** order and the tool returned it with no fallback
  flag — so matchup grades looked real but were alphabetical. The fallback is now
  genuinely neutral (all teams rank 16) and the response carries `is_fallback`
  plus a ⚠️ low-confidence message, mirroring `get_strength_of_schedule`.

### Added
- **`get_weather_forecast` now reports `forecast_unavailable`.** Games beyond
  Open-Meteo's ~16-day horizon were already flagged per-game as
  `impact.severity="unknown"`; the response now also carries a top-level count
  (and a message note) so callers planning ahead aren't misled by empty weather
  fields reading as "calm".

## [0.7.1] - 2026-08-07

### Fixed
- **`get_team_injuries` now returns real injury data (names, status, body part,
  return date).** ESPN's Core API returns the team injury list as bare
  `{"$ref": …}` links; the tool treated each item as a complete object, so every
  field came back empty (`player_name: null`, `status: "Unknown"`). It now
  follows both hops — the injury ref and the nested athlete ref — concurrently
  (bounded fan-out), and surfaces `player_name`, `position`, `status`, `type`
  (body part), `description`, `return_date` and a fantasy `severity`. Inline
  responses are still handled (back-compat), and "Injured Reserve" now maps to
  `High` severity.
- **`get_coaching_staff` now resolves the head coach and fills in coordinators.**
  The ESPN coach object has no `displayName`/`position`, so the coach name came
  back empty and no head coach was identified; the name is now built from
  `firstName`/`lastName` and the coach returned by ESPN's team `/coaches`
  endpoint (which exposes only the head coach) is promoted to `head_coach`.
  Because ESPN never exposes coordinators, `offensive_coordinator` /
  `defensive_coordinator` are now enriched **best-effort from the Wikipedia
  season-page infobox** (`off_coach`/`def_coach`) — with a `coordinator_source`
  field and an honest `note` about the partial coverage. Adds an optional
  `season` argument (defaults to the current NFL season).
- **`get_all_coaching_staffs` now returns head coaches (was 0/32).** The coaches
  URL was built as `f"{team_url}/coaches"` where `team_url` already carried a
  `?lang=…` query string, producing a broken URL (`…?lang=…/coaches`), so every
  team came back `head_coach: null, coach_count: 0`. The URL is now built from
  the numeric team id and the head-coach name is resolved from `firstName`/
  `lastName`.

## [0.7.0] - 2026-08-05

### Changed
- **Upgraded to FastMCP 4 (`>=4.0.0b1`) and moved the HTTP transport to stateless
  MCP (the sessionless `2026-07-28` protocol).** FastMCP 4 rebuilds on MCP Python
  SDK v2 and serves the sessionless `2026-07-28` protocol via mode negotiation.
  `main()` now enables `stateless_http` on `app.http_app(path="/mcp", …)`, so the
  Streamable HTTP transport keeps **no** server-side session state and issues no
  `Mcp-Session-Id` — the server can scale horizontally behind a plain round-robin
  load balancer with no sticky sessions or shared session store. Set
  `NFL_MCP_STATELESS_HTTP=0` to fall back to the session-based transport for
  older, handshake-era clients. The background-prefetch lifespan is now registered
  through FastMCP's public `lifespan=` constructor argument instead of
  monkey-patching the ASGI app's internal `router.lifespan_context`. No tool
  implementations changed; the codebase used none of the removed v4 APIs
  (`ctx.sample`/`list_roots`/`elicit`, constructor transport kwargs, etc.). Full
  suite green (906 passed, 2 skipped). See `FASTMCP_4_UPGRADE.md`.
- **Pinned `httpx<1` and `pydantic<2.14`.** Defensive upper bounds so a
  `uv`/`pip` resolution during the FastMCP 4 beta can't pull `httpx==1.0.dev*`
  (breaking-major dev release) or `pydantic==2.14.0a*` (alpha). `requirements.lock`
  was regenerated with `--prerelease=allow` accordingly.
- **`get_trending_players` now surfaces `full_name`/`position`/`team` at the top
  level of each entry, with a team fallback.** Previously the identity fields were
  only reachable under the nested `enriched` object, so naive consumers saw bare
  Sleeper player IDs. The three key fields are now mirrored to the top level
  (additive — `enriched` is unchanged), and `team` falls back to the raw Sleeper
  `team` field when the athlete cache's `team_id` column is blank (genuine free
  agents stay `null`).

### Fixed
- **`get_nfl_news` HTTP 403 from ESPN — branded User-Agent now identifies via a
  project URL.** ESPN's `site.api.espn.com` WAF started rejecting the plain
  `NFL-MCP-Server/<version> (…)` User-Agent with `403 Forbidden`, which broke
  `get_nfl_news` (and would also affect the `teams`/`scoreboard` `site.api`
  endpoints). The base User-Agent now embeds the standard bot-identification
  comment `(+https://github.com/gtonic/nfl_mcp)`, which ESPN accepts. As a
  belt-and-suspenders fallback, `get_nfl_news` retries once with httpx's default
  User-Agent if a `403` still comes back.

### Added
- **Periodic athletes-cache refresh in the background prefetch.** Player→team
  assignments change over the offseason and season (signings, trades, releases),
  which left the Sleeper athletes cache stale — e.g. trending players showing an
  outdated team. When prefetch runs (`NFL_MCP_PREFETCH=1` + `NFL_MCP_ADVANCED_ENRICH=1`)
  the athletes cache is now refreshed once at startup and then on a cadence
  (default **daily**). Controlled by `NFL_MCP_PREFETCH_ATHLETES` (default on) and
  `NFL_MCP_PREFETCH_ATHLETES_INTERVAL` (seconds, default `86400`); the refresh is
  best-effort (failures are logged, never fatal) and its config is surfaced in the
  `/health` `prefetch` block.
- **Configurable database path via `NFL_MCP_DB_PATH`.** The SQLite cache path now
  falls back to the `NFL_MCP_DB_PATH` environment variable (default
  `nfl_data.db`). The default is resolved inside `NFLDatabase.__init__`, so
  *every* `NFLDatabase()` call in the codebase honors it — point it at a mounted
  volume (e.g. `NFL_MCP_DB_PATH=/data/nfl_data.db` + `-v nfl-mcp-data:/data`) to
  persist the warmed cache across container restarts instead of re-initializing
  each time. An explicit `db_path` argument (e.g. a test's temp file) still wins.

## [0.6.7] - 2026-07-27

### Security
- **Multi-stage Docker build — drops `gcc`/`binutils` from the runtime image.**
  The build stage keeps the C toolchain (to compile any sdist-only dependency)
  and installs everything into an isolated virtualenv; the runtime stage copies
  only that venv, so the shipped image carries no `gcc`/`binutils`. `binutils`
  was the source of the large majority of the image scanner's findings (broad
  CVE surface, reported across ~8 sub-packages), so this removes that entire
  class of CVEs — and shrinks the image. The remaining findings are Debian
  base-OS packages Debian itself rates *negligible* with no fix available
  (`under investigation`), inherent to any Debian-based image.

## [0.6.6] - 2026-07-27

### Changed
- **Started splitting the `sleeper_tools.py` monolith — enrichment layer
  extracted.** Moved the ~1,000-line enrichment/data-fetch layer (schedule,
  snaps, injuries, practice reports and weekly-usage fetchers + the
  usage/opponent enrichment helpers, plus `ADVANCED_ENRICH_ENABLED`) into a new
  `nfl_mcp/sleeper_enrichment.py`. `sleeper_tools.py` re-exports it, so every
  `sleeper_tools.<name>` reference and import is unchanged — a behavior-preserving
  refactor. Full suite green; a few white-box tests were repointed to patch the
  enrichment module directly.
- **Split the `sleeper_tools.py` monolith — strategic-planning cluster
  extracted.** Moved the ~670-line strategic-planning tools
  (`get_strategic_matchup_preview`, `get_season_bye_week_coordination`,
  `get_trade_deadline_analysis`, `get_playoff_preparation_plan`) into a new
  `nfl_mcp/sleeper_strategy.py`. These are top-level *consumers*, so
  `sleeper_tools.py` re-exports them at the end of the module (after the core
  tools exist) to keep the imports acyclic. With enrichment + strategy out,
  `sleeper_tools.py` is now ~1,370 lines (from 3,022). Behavior-preserving; a few
  white-box tests were repointed to patch the strategy module.
- **Split the `sleeper_tools.py` monolith — transactions extracted.** Moved
  `get_transactions` (week-inferring, robust) and `get_traded_picks` into a new
  `nfl_mcp/sleeper_transactions.py`, importing the primitives they need
  (`get_nfl_state`, `_init_db`, `_enrich_single`, `_enrich_usage_and_opponent`)
  and re-exported from `sleeper_tools`. With enrichment + strategy + transactions
  out, **`sleeper_tools.py` is now ~1,110 lines (from 3,022 — a 63% reduction)**;
  league/roster is the remaining core. Behavior-preserving; the transactions
  white-box tests were repointed to the new module.

### Fixed
- **Strategic-planning error paths crashed on an upstream failure.** All four
  strategic tools passed their fallback `data` dict positionally to
  `create_error_response()`, which landed in the `error_type` parameter and
  collided with the `error_type=` keyword (`TypeError: got multiple values`).
  The branch was never exercised until the split's tests hit it. Fixed (pass
  `data=`) and added a regression test.

### Security
- **Container-image hardening (CVE reduction).** The Docker build now runs
  `apt-get upgrade` to pull Debian security patches (glibc/ncurses/sqlite/zlib/…),
  upgrades the bundled pip build tooling (`wheel`/`setuptools` — clears the
  `wheel` advisory), and **drops `curl` from the image** (the health check now
  uses Python's stdlib), removing the curl/libcurl findings. `requirements.lock`
  already pins a fixed `jaraco-context` (6.1.2).
- **Docker base bumped to `python:3.13-slim`** (from 3.11-slim) to clear the
  CPython stdlib CVEs the scanner flagged (fixed only in 3.13+). `requirements.lock`
  was regenerated for 3.13 (drops the 3.11-only backports), and the CI test matrix
  now includes **3.13** so the container's runtime is actually tested. The app
  still supports 3.11+ (`requires-python >=3.11`). Remaining image findings are
  Debian packages still "under upstream investigation" — mitigated by rebuilding
  regularly.

## [0.6.5] - 2026-07-27

### Added
- **Type checking (mypy) as a report-only CI job** — added a `[tool.mypy]`
  config (lenient, `check_untyped_defs`) and a **non-blocking** `typecheck` CI
  job. It's a signal while the code is progressively typed, not a merge gate.
  The first pass already caught real bugs (see Fixed).
- **Handcuff mapping** (`nfl_mcp/handcuff_tools.py` + new MCP tool
  `get_handcuff_map`) — for each RB on your Sleeper roster it reads the team
  depth chart, identifies the contingent-value backup, and flags whether that
  handcuff is a **free agent** (grab it), **yours** (secured) or an
  **opponent's**, listing securable free agents first. Turns the usual "secure
  your handcuffs" advice into an actionable list. Verified live (CMC → Jordan
  James, Saquon Barkley → Tank Bigsby); the depth-chart parsing was corrected to
  ESPN's real grid shape (each row is a starter + backups, injury tags stripped).
- **Win-probability lineup optimizer** (`nfl_mcp/win_probability.py` + new MCP
  tool `get_win_probability_lineup`) — optimizes **P(beating a specific
  opponent)** instead of E[points], the biggest strategic edge left in
  season-long fantasy. Each player is a `Normal(mean, sd)` (sd from the
  floor/ceiling band or position volatility); team totals combine so
  `P(win) = Φ(Δmean / √Σvar)` (exact). Lineup selection maximizes P(win) via
  local search over bench swaps, which **automatically recommends the ceiling
  lineup when you're the underdog and the floor lineup when you're favored**, and
  reports the win-probability gain over the points-optimal lineup. Composes with
  `project_players`. Credits **QB↔same-team pass-catcher (WR/TE) stacks** with a
  positive covariance (default ρ=0.35), so a stack's wider ceiling is valued when
  you're the underdog; the recommendation reports any stacks it used.
- **Opportunity-based projection baseline** (`nfl_mcp/opportunity.py` + new MCP
  tool `get_opportunity_projections`) — projects next-week PPR points from
  recency-weighted trailing **volume** (targets/carries; QB pass attempts) ×
  points-per-opportunity **shrunk toward a position prior**, instead of
  rank-bucket PPG. Volume is stickier than points, so it orders players better.
  **Backtested on real 2024 data (n=2505 player-weeks): MAE 5.78 → 5.70 (+1.4%),
  Spearman 0.470 → 0.494** — beating both the trailing-PPG baseline *and* the
  full matchup/usage multiplier stack, with the biggest gains at RB and TE. Wired
  into the backtest harness (`evals/backtest`) as an `opportunity` model so it
  stays measured. (Red-zone share isn't in the nflverse `player_stats` feed;
  making this the default `project_player` baseline is the justified next step.)
- **Weather / wind tool** (`nfl_mcp/weather_tools.py`) — new MCP tool
  `get_weather_forecast` reports per-game wind/precipitation/temperature from
  **Open-Meteo** (free, no API key) using static stadium coordinates + dome
  flags, and flags passing/kicking/running impact (wind ≥15 mph fades passing;
  kickers hit hardest; dome games neutral), worst-weather-first. Ships a
  reusable `weather_multiplier` heuristic. Live-verified against Open-Meteo.
- **Weather backtested and wired opt-in.** Added a `weather` model to
  `evals/backtest` (joins nflverse per-game recorded wind/roof to each
  player-week) to answer whether wind actually improves projections. Finding on
  2024: on the full slate the effect is within noise (MAE 5.783 → 5.782), but on
  the subset where it applies — passing (QB/WR/TE) in windy outdoor games,
  wind ≥ 15 mph, n=90 — it helps directionally (MAE 5.138 → 5.115, Spearman
  0.4938 → 0.4963). So the weather factor is **opt-in, not always-on**:
  `project_player`/`project_players` apply it only when the caller supplies
  `wind_mph`/`is_dome` (e.g. from `get_weather_forecast`), reported as
  `breakdown.weather_mult`. Small and rare, but real where it bites — and it
  never hurts.
- **Streaming planner** (`nfl_mcp/streaming_tools.py`) — new MCP tool
  `get_streaming_options` ranks weekly streaming options per position over the
  next 1-4 weeks: QB/RB/WR/TE by opponent defense-vs-position ease, **DST by
  opponent-offense weakness**, **K by own-offense strength**. Schedule-based and
  key-free. Adds `matchup_tools.fetch_offense_rankings` (nflverse points-scored
  per team, mirror of the defense rankings) to power the DST/K signals, with the
  same prior-season fallback (`offense_source_season` / `*_is_fallback`).
  Verified end-to-end against real 2025 data (Lions the #1 K stream, as
  expected). K improves further once the weather/wind factor lands. Optional
  `league_id` annotates each option with **free-agent availability** (clean for
  DST via the team-abbrev id; K/QB/TE/RB/WR list the team's players at that
  position), and `only_available=True` keeps just the streamers you can actually
  add.
- **Strength-of-schedule tools** (`nfl_mcp/sos_tools.py`) — new MCP tools
  `get_strength_of_schedule` (arbitrary week range) and `get_playoff_sos`
  (fantasy weeks 15-17) that rank NFL teams by schedule difficulty per position
  using the existing defense-vs-position rankings. Reports a 0-100 ease score
  (higher = softer schedule), ranks teams easiest-first, and — before a season
  has live data — transparently falls back to the prior season's defense
  rankings (`strength_source_season` / `strength_is_fallback`). Purely additive;
  does not touch the projection engine. Verified end-to-end against real 2025
  playoff-week schedules.
- **Pinned dependency lockfile for reproducible Docker builds** — added
  `requirements.lock` (228 fully-pinned transitive deps, generated via
  `uv pip compile requirements.txt --python-version 3.11`). The Dockerfile now
  installs from the lockfile instead of the floor-pinned `requirements.txt`, so
  image builds are deterministic. Regenerate with the command in the lockfile
  header when bumping `requirements.txt`.
- **Ruff linting with a CI gate** — added `[tool.ruff]` config (rule families
  `F`/`B`/`I`) and a `lint` job to CI that blocks the Docker build. This freezes
  the current quality: unused imports, undefined names, real bug patterns and
  import order now fail CI. The initial pass auto-removed ~150 unused imports and
  sorted imports across the codebase. Higher-volume stylistic debt (blind-except
  `BLE001`, `try/except/pass`, line length, whitespace, annotation style) is
  intentionally deferred to a follow-up cleanup so the gate lands green; a
  type-checker (mypy/pyright) is the planned next step.
- **`live` pytest marker** — tests that hit real external APIs (Sleeper/ESPN) are
  tagged `@pytest.mark.live` and skipped by default (opt in with `--run-live`,
  wired via `tests/conftest.py`). The unit suite now runs fully offline and
  deterministically; the same guarantees are covered by the data-source
  contracts watchdog under `evals/`.

### Changed
- **Lint-debt cleanup + expanded ruff gate** — grew the ruff rule set from
  `F`/`B`/`I` to also enforce whitespace (`E`/`W`), pyupgrade modernization
  (`UP`), simplifications (`SIM`), comprehensions (`C4`), `PIE`, Ruff-native
  checks (`RUF`) and timezone-aware datetimes (`DTZ`), and auto-fixed ~4,800
  findings in one sweep: trailing/blank-line whitespace, Python-3.11 native type
  annotations (`List[x]`→`list[x]`, `Optional[x]`→`x | None`), f-string
  conversions, comprehension and redundancy cleanups. Also fixed the deprecated
  `datetime.utcnow()` → `datetime.now(UTC)`. Deliberately **not** enforced
  (documented in `pyproject.toml`): blind-except `BLE001` (an intentional
  best-effort pattern here), line length `E501`, ambiguous-unicode (emoji/text),
  and a short list of manual-only style nits. No behavior change; full suite
  green. A type checker (mypy/pyright) is the planned next step.
- **`project_player`/`project_players` default to the opportunity baseline** when
  `season` + `week` are supplied — the backtested opportunity projection
  (trailing nflverse volume × shrunk efficiency) replaces rank-bucket PPG as the
  base. The usage multiplier is skipped in that path (volume trend is already in
  the base) while matchup / environment / injury still apply. Players without
  enough nflverse history (rookies, preseason, K/DST) and calls that omit
  season/week transparently fall back to the rank-bucket baseline — fully
  backward compatible. The breakdown now reports `base_source`. This wires the
  measured EV win (PR #116) into the tools start/sit and lineups already use.
- **Docs split** — the README was slimmed from a ~58 KB monolith to a concise,
  feature-oriented overview (~140 lines) with a complete grouped catalog of all
  registered tools (including the new SOS / streaming / weather tools). Setup,
  configuration, architecture, data sources, the eval suite, CI/CD and security
  moved into a new **[docs/TECHNICAL.md](docs/TECHNICAL.md)**; the full per-tool
  reference stays in `AGENT.md`. Also corrected the stale "Python 3.9+"
  prerequisite (the package requires 3.11+) and added Open-Meteo to the
  documented data sources.

### Fixed
- **Missing `ErrorType.API_ERROR` / `ErrorType.NOT_FOUND`** — several error paths
  in `sleeper_tools.py`/`nfl_tools.py` referenced these enum members, which
  didn't exist, so hitting those paths raised `AttributeError`. Added the
  members. Surfaced by the new mypy pass.
- **Missing `database.get_nfl_database()`** — `nfl_tools` imported this factory
  (advanced-enrichment cache paths) but it was never defined, raising
  `ImportError` at runtime. Added it. Surfaced by the new mypy pass.
- **Package `authors` metadata** — replaced the `nfl@example.com` placeholder
  with the real maintainer (`gtonic <tom.geiger@alp54.com>`).
- **`get_draft_picks` silently returned un-enriched picks** — a duplicate,
  non-enriching definition later in `sleeper_tools.py` shadowed the intended
  enriched implementation (Python keeps the last definition), so callers never
  got the additive `player_enriched` field. Surfaced by the new lint gate
  (`F811`); removed the duplicate so enrichment is active again.
- **`requires-python` now correctly declares `>=3.11`** — the package imports
  `datetime.UTC` (Python 3.11+) across ~9 modules and `tomllib` in `health.py`,
  so it never actually ran on 3.10 despite `pyproject.toml` advertising `>=3.10`.
  CI only tests 3.11/3.12, so the mismatch went unnoticed. Dropped the stale
  `Programming Language :: Python :: 3.10` classifier; README badge, CI matrix
  and Dockerfile (`python:3.11-slim`) were already on 3.11.

### Security
- **SSRF hardening for `crawl_url`** — the only tool fetching arbitrary,
  caller-supplied URLs previously validated the scheme only. It now resolves
  the host and refuses any request to a loopback, private, link-local (incl.
  the `169.254.169.254` cloud-metadata endpoint), multicast, reserved or
  otherwise non-global address, normalizing decimal/octal/IPv6/IPv4-mapped IP
  literals. Redirects are followed manually (max 5 hops) with **every hop
  re-validated**, closing the redirect-into-private-network bypass. An
  intentional `NFL_MCP_ALLOW_PRIVATE_URLS` opt-in is available for trusted,
  isolated deployments. `validate_url_enhanced()` now uses the same
  `ipaddress`-based check for IP literals instead of brittle string prefixes.
  See [SECURITY.md](SECURITY.md) for the residual DNS-rebinding note and the
  network-exposure/authentication guidance.

## [0.6.0] - 2026-07-26

### Fixed
- **Draft starter requirements now count all Sleeper flex variants** — validating
  the live draft flow against a real 10-team league surfaced that
  `slots_rec_flex` (and `slots_wr_te`) were ignored, undercounting FLEX and
  skewing the roster-need weighting in `recommend_draft_pick`.

### Added
- **Draft-Day Playbook** (`docs/DRAFT_DAY.md`) + **live "war room" watcher**
  (`evals/live/draft_watch.py`): the playbook documents the full before/during
  draft workflow, how to read the recommendations, and where the tool leads
  (value rounds) vs where your judgment does (bench depth / handcuffs). The
  watcher polls a live Sleeper draft and recommends a pick each time you're on
  the clock, flipping to a bench-depth overlay once your starters are full.
  Distilled from a full live run against a real Sleeper draft.
- **Pre-draft flight check** (`evals/live/validate_draft.py`): runs the real
  Sleeper draft flow (`get_draft` → `get_draft_picks` → `recommend_draft_pick`)
  against your actual league/draft by username, league id or draft id — a
  green/red pre-flight before draft day. Verified end-to-end against a real
  completed Sleeper draft.
- **Evals — agent tool-routing** (`evals/agent/`, Eval Layer C): scenarios of
  realistic prompts → the tool(s) an assistant should call, with tool schemas
  derived from the live registry. A key-gated runner checks the model routes
  correctly (single-turn); offline guards (scenario/schema/registry validity,
  "every tool still has a description") run in normal CI so tool-description
  regressions are caught on every PR. On-demand `agent-evals.yml` workflow.
- **Evals — data-source contract checks** (`evals/contracts/`, Eval Layer B): a
  daily, non-blocking `contracts.yml` workflow that hits FantasyCalc / nflverse /
  Sleeper / ESPN and asserts the fields we depend on (`sleeperId`, `off_snp`,
  `opponent_team`, …) still exist — the early-warning system that would have
  caught the ESPN/FantasyPros defense-rankings breakage immediately. Critical
  failures fail the job; offline runner tests included.

### Changed
- **Matchup multiplier is now position-specific** (`matchup_multiplier()` in
  projections), tuned by the backtest: RB full weight, TE half, QB a quarter,
  WR off. The old flat ±10% over-adjusted and *hurt* QB/WR accuracy; the tuned
  version now improves projections on backtest instead of degrading them
  (measure → change → re-measure, see `evals/README.md`).

### Added
- **Evals — projection accuracy backtest** (`evals/backtest/`, Eval Layer A): a
  leak-free walk-forward backtest that measures whether the projection engine's
  multipliers beat a trailing-PPG baseline against real nflverse outcomes
  (MAE/RMSE/Spearman), and tunes the matchup strength. Imports the live constants
  so it evaluates production. Scheduled, non-blocking `evals.yml` workflow +
  `evals/README.md` documenting the 3-layer eval philosophy and findings.
  (Finding: the flat ±10% matchup multiplier over-adjusts and should be
  position-specific — helps RB/TE, hurts QB/WR.)
- **Playoff odds** (`playoff_tools.py`) — `get_playoff_odds` Monte-Carlos the rest
  of the regular season (each team scores ~ Normal around its points-per-game),
  ranks by record then points, and reports each team's playoff probability and
  average seed. Optional win/lose-this-week swing for your roster.

### Fixed
- **Defense-vs-position rankings now use real data** (nflverse weekly stats:
  fantasy points allowed per game, per defense, per position), replacing the
  broken ESPN/FantasyPros HTML paths that always fell back to alphabetical
  placeholders. This makes the matchup factor meaningful in-season for
  projections, start/sit and opponent analysis; in the preseason (no data yet)
  it honestly reports an `unknown` matchup instead of a fake rating.

### Added
- **Weekly projections** (`projections.py`) — transparent, no scraping/keys:
  `projected = base_ppg(position rank) × matchup × Vegas game environment × usage
  × injury`, with floor/ceiling, confidence and a full breakdown. Tools
  `project_player`, `project_players`. The lineup optimizer now **auto-fills
  projected points**, so start/sit works without manual point entry.
- **FAAB bid recommendations** (`faab_tools.py`) — `recommend_faab_bid` turns a
  waiver claim into a bid (% of budget + absolute) from real market value, the
  marginal upgrade for your roster, league demand (trending adds), and your
  remaining budget / weeks left, with a tier and transparent breakdown.

## [0.5.16] - 2026-07-19

### Added
- **Consensus player values** (`player_values.py`) backed by FantasyCalc (no API
  key), format-aware (PPR / superflex / league size / dynasty), cached in SQLite
  and memory. New tools: `get_player_values`, `get_player_value`.
- **Draft assistant** (`draft_tools.py`):
  - `get_draft_board` — tiered board ranked by Value-Based Drafting (VBD).
  - `recommend_draft_pick` — live Sleeper-draft recommendations with roster-need
    weighting, value-cliff and positional-run detection.
  - `simulate_draft` — offline snake-draft rehearsal (solo, repeatable) with
    realistic opponents, starting-lineup grading, and aggregate structure over
    many runs.
- **CI/CD pipeline** (`.github/workflows/ci.yml`): pytest on Python 3.11 & 3.12,
  then build and publish a Docker image to GHCR (`ghcr.io/gtonic/nfl_mcp`) on
  `main` and version tags; PRs build-only.
- `.dockerignore` (keeps local state out of the image), Dependabot config,
  and project docs (`CONTRIBUTING.md`, `SECURITY.md`, `CODEOWNERS`).

### Changed
- **Trade analyzer** now uses real market values instead of a flat 50-point
  heuristic; derives the league format from Sleeper settings and flags lopsided
  trades with value evidence.
- Matchup and Vegas tools surface fallback/placeholder data honestly (e.g. missing
  `ODDS_API_KEY`, no live defense data) instead of emitting confident-but-empty
  recommendations.

### Fixed
- Green test suite (previously 49 failing): response-schema drift, stale
  assertions, wrong patch targets, and two real bugs — a waiver `None`-comparison
  crash and a coaching role-classification substring mismatch.
- Aligned `requirements.txt` and `pyproject.toml` dependencies; documented
  `ODDS_API_KEY`; removed a stray dev script.

[Unreleased]: https://github.com/gtonic/nfl_mcp/compare/v0.10.0...HEAD
[0.10.0]: https://github.com/gtonic/nfl_mcp/compare/v0.9.5...v0.10.0
[0.9.5]: https://github.com/gtonic/nfl_mcp/compare/v0.9.0...v0.9.5
[0.9.0]: https://github.com/gtonic/nfl_mcp/compare/v0.8.5...v0.9.0
[0.6.0]: https://github.com/gtonic/nfl_mcp/compare/v0.5.16...v0.6.0
[0.5.16]: https://github.com/gtonic/nfl_mcp/releases/tag/v0.5.16
