# NFL MCP — Technical Guide

Setup, configuration, architecture and operations for the NFL MCP server. For
what the server *does* (features, tool catalog), see the [README](../README.md);
for the full per-tool reference see [AGENT.md](../AGENT.md).

---

## Requirements

- **Python 3.11+** (the package uses `datetime.UTC`/`tomllib`; CI tests 3.11 & 3.12)
- **Docker** (optional, for containerized deployment)
- **[Task](https://taskfile.dev/installation/)** (optional, for the Taskfile shortcuts)

## Installation

```bash
git clone https://github.com/gtonic/nfl_mcp.git
cd nfl_mcp
pip install -r requirements.txt
pip install -e ".[dev]"
```

For reproducible installs, `requirements.lock` pins every transitive dependency
(generated with `uv pip compile requirements.txt --python-version 3.13`); the
Docker image installs from it.

## Running the server

The server speaks **MCP over HTTP** at `http://localhost:9000/mcp/` (port 9000,
entrypoint module `nfl_mcp.server`). A non-MCP health endpoint lives at
`GET /health` → `{"status":"healthy","service":"NFL MCP Server","version":"0.10.0",...}`.
`status` is `healthy` (200), `degraded` (200, an upstream circuit breaker is
open; `open_circuit_breakers` names it) or `unhealthy` (503, the database check
failed). Set `NFL_MCP_METRICS=1` to also expose Prometheus counters at
`GET /metrics`. Startup cache warm-up runs in the background, so both answer
as soon as the process is up. With `NFL_MCP_AUTH_TOKEN` set, `/health` without
the token returns only `status`/`service`/`version` (same status code, so the
Docker HEALTHCHECK keeps working) and `/metrics` requires the token.

A local run binds **127.0.0.1** by default (`NFL_MCP_HOST` to change it); the
Docker image sets `NFL_MCP_HOST=0.0.0.0` so the published port reaches it —
publish it as `-p 127.0.0.1:9000:9000` unless you also set a token.

```bash
# Local
python -m nfl_mcp.server

# Docker — published image (CI publishes to GHCR on push to main and on tags)
docker run --rm -p 127.0.0.1:9000:9000 -v nfl-mcp-data:/data ghcr.io/gtonic/nfl_mcp:latest
# ...or pin a version tag, e.g. ghcr.io/gtonic/nfl_mcp:0.6.0

# Docker — build locally
docker build -t nfl-mcp-server .
docker run --rm -p 127.0.0.1:9000:9000 -v nfl-mcp-data:/data nfl-mcp-server

# Taskfile
task run          # run locally
task run-docker   # run in Docker
task all          # full pipeline
```

The SQLite database is only a **cache** (athletes, schedules, enrichment) and
repopulates from the source APIs on demand. The image stores it at
`NFL_MCP_DB_PATH=/data/nfl_data.db` on a declared `VOLUME /data`; mount a named
volume there to keep the warmed cache across container re-creation:

```bash
docker volume create nfl-mcp-data
docker run -d --name nfl-mcp -p 127.0.0.1:9000:9000 \
  -v nfl-mcp-data:/data \
  ghcr.io/gtonic/nfl_mcp:latest
```

A **named volume** is recommended over a host bind-mount — SQLite needs proper
file locking, which named volumes provide reliably on Docker Desktop (macOS/
Windows). The container runs as non-root uid 1000, so a bind-mounted host
directory would need to be writable by that uid.

## Going live: connect your AI client

Recommended production start with enrichment + cache warming:

```bash
docker run -d --name nfl-mcp -p 127.0.0.1:9000:9000 -v nfl-mcp-data:/data \
  -e NFL_MCP_ADVANCED_ENRICH=1 \   # real snap%/usage enrichment (in-season)
  -e NFL_MCP_PREFETCH=1 \          # warm caches in the background
  -e ODDS_API_KEY=your_key_here \  # optional: live Vegas lines (the-odds-api.com)
  ghcr.io/gtonic/nfl_mcp:latest

curl -s http://localhost:9000/health | jq .status   # -> "healthy"
```

**Claude Code (CLI):**
```bash
claude mcp add --transport http nfl-mcp http://localhost:9000/mcp/
# then in a session:  /mcp   (verify "nfl-mcp" is connected and lists tools)

# with NFL_MCP_AUTH_TOKEN set on the server:
claude mcp add --transport http nfl-mcp http://localhost:9000/mcp/ \
  --header "Authorization: Bearer $NFL_MCP_AUTH_TOKEN"
```

**Claude Desktop / Cursor / other stdio clients** — bridge via
[`mcp-remote`](https://www.npmjs.com/package/mcp-remote):
```json
{
  "mcpServers": {
    "nfl-mcp": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://localhost:9000/mcp/"]
    }
  }
}
```

**Programmatic (Python):**
```python
from fastmcp import Client
async with Client("http://localhost:9000/mcp/") as client:
    print(await client.call_tool("get_player_values", {"scoring": "ppr"}))
```

**Point it at your Sleeper league:** ask your assistant *"My Sleeper username is
`your_name` — find my 2026 leagues"* (runs `get_user` → `get_user_leagues`), or
read the `league_id` from the app URL `sleeper.com/leagues/<league_id>/...`.

### Live draft CLIs (`evals.live`)

```bash
# Pre-draft flight check against your real league/draft
python -m evals.live.validate_draft --username your_sleeper_name --season 2026
#   ...or --league-id <id> / --draft-id <id>

# Live "war room" — recommends a pick each time you're on the clock
python -m evals.live.draft_watch --draft-id <draft_id> --my-slot 4
```

## Configuration

Configuration comes from environment variables and/or a config file
(`config.example.json` / `config.example.yml` show the shape). Environment
variables take precedence.

### Environment variables

| Variable | Meaning |
|---|---|
| `ODDS_API_KEY` | Enables live Vegas lines/totals ([the-odds-api.com](https://the-odds-api.com)). Without it, Vegas tools return neutral placeholders. Player values (FantasyCalc) need **no** key. |
| `NFL_MCP_ADVANCED_ENRICH` | `1` enables snap%, opponent, practice status and usage-trend enrichment (Schema v8). Also lets schedule fetches run. |
| `NFL_MCP_DB_PATH` | Path to the SQLite cache file (default `nfl_data.db`, relative to the working dir). Point it at a mounted volume — e.g. `/data/nfl_data.db` — to persist the warmed cache across restarts. |
| `NFL_MCP_ALLOW_PRIVATE_URLS` | `1` lets `crawl_url` reach private/loopback addresses. Off by default (SSRF protection — see [SECURITY.md](../SECURITY.md)). |
| `NFL_MCP_PREFETCH` | `1` enables background data prefetch (cache warming). |
| `NFL_MCP_TOOL_PROFILE` | Which tools are registered: `season` (default, 62 tools — no draft, coaching, admin cache refreshes, `get_league_leaders`, `get_cbs_expert_picks`), `offseason` (46 — draft and coaching, no in-season-only tools) or `full` (all 79). Logged at startup and reported by `/health` under `tools`. |
| `NFL_MCP_PREFETCH_INTERVAL` | Prefetch interval, seconds (default 900). |
| `NFL_MCP_PREFETCH_SNAPS_TTL` | Snap-data TTL, seconds (default 900). |
| `NFL_MCP_PREFETCH_SCHEDULE_WEEKS` | Weeks of schedule to prefetch (default 4). |
| `NFL_MCP_PREFETCH_ATHLETES` | `1` (default) refreshes the Sleeper athletes cache (player names/teams/positions) during prefetch — once at startup and then every interval below. `0` disables it. |
| `NFL_MCP_PREFETCH_ATHLETES_INTERVAL` | Athletes-cache refresh interval, seconds (default 86400 = daily). |
| `NFL_MCP_PREFETCH_NEWS` | `1` (default) polls player news during prefetch (`news` scope). |
| `NFL_MCP_PREFETCH_NEWS_INTERVAL` | News poll interval, seconds (default 2700 = 45 min). |
| `NFL_MCP_PREFETCH_NEWS_GAMEDAY_INTERVAL` | News poll interval in the game-day windows (Sun 10:00-20:30 ET, Mon/Thu 17:00-20:30, Sat 14:00-20:30), seconds (default 900). |
| `NFL_MCP_NEWS_SOURCES` | News sources `espn_fantasy`, `nbc`, `cbs` (default all): a comma list keeps those, `-name` drops one (`-nbc` = all but NBC), `none` stops them. |
| `NFL_MCP_NEWS_NBC_PAGES` / `NFL_MCP_NEWS_NBC_FIRST_PAGES` | NBC Sports pages read per poll (default 3) and on the first poll (default 12); 10 s apart (robots.txt crawl delay). |
| `NFL_MCP_TIMEOUT_TOTAL` | Total HTTP request timeout (e.g. `45.0`). |
| `NFL_MCP_RATE_LIMIT_DEFAULT` | Default outbound rate limit (requests/min). |
| `NFL_MCP_NFL_NEWS_MAX` | Max NFL news items. |
| `NFL_MCP_SERVER_VERSION` | Server version string reported by `/health`. |
| `NFL_MCP_LOG_LEVEL` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL` (default `INFO`). |
| `NFL_MCP_HOST` / `NFL_MCP_PORT` | Bind address/port (default `127.0.0.1:9000`; the Docker image sets `0.0.0.0`). |
| `NFL_MCP_AUTH_TOKEN` | Shared secret. When set, `/mcp` requires `Authorization: Bearer <token>` (constant-time compare, 401 otherwise), `/metrics` too; `/health` answers everyone but shows details only with the token. Unset = no auth (loopback use). |
| `NFL_MCP_ALLOWED_HOSTS` | Extra `Host` header values (comma list, `*` wildcards, e.g. `nfl-mcp,*.lan`) on top of `localhost,127.0.0.1,::1`. Other hosts get 421 (DNS-rebinding guard). Needed when clients reach the server by another name (compose service name, LAN hostname, reverse proxy). |
| `NFL_MCP_ALLOWED_ORIGINS` | Extra browser origins (comma list). A request whose `Origin` is present and neither loopback, same-origin nor listed gets 403. Non-browser clients send no `Origin`. |
| `NFL_MCP_HTTPX_LOG_LEVEL` | Level for the httpx/httpcore loggers (default `WARNING`; at `INFO` they log every request URL). API keys and bearer tokens are masked in all log output regardless. |
| `NFL_MCP_CRAWL_MAX_BYTES` | Byte cap on a `crawl_url` body after decompression (default 2 MB). |

### Config file (`config.yml`)

```yaml
timeout:
  total: 45.0
  connect: 15.0
limits:
  nfl_news_max: 75
  athletes_search_max: 150
rate_limits:
  default_requests_per_minute: 120
security:
  max_string_length: 2000
```

## Architecture

```
nfl_mcp/
├── nfl_mcp/                 # Main package
│   ├── server.py           # FastMCP server (thin: lifespan + health + registry)
│   ├── tool_registry.py    # Single place every MCP tool is registered (+ profiles)
│   ├── tools/              # The tool wrappers, one module per domain (league, lineup,
│   │                       #   waiver, trade, projection, matchup, injury, news, ...)
│   ├── database.py         # NFLDatabase (assembled from db/ mixins) + shared instance
│   ├── db/                 # Connection pool, schema migrations, one mixin per concern
│   ├── config.py           # Shared config, HTTP client, validation, SSRF guard
│   ├── config_manager.py   # Env/file configuration model
│   ├── projections.py      # Transparent weekly point projections
│   ├── matchup_tools.py    # Defense-vs-position + offense strength (nflverse)
│   ├── sos_tools.py         # Strength of schedule (ROS / playoff weeks)
│   ├── streaming_tools.py   # Weekly DST/K/QB/TE streaming planner
│   ├── weather_tools.py     # Open-Meteo wind/weather + fantasy impact
│   ├── vegas_tools.py       # The Odds API lines / implied totals
│   ├── sleeper_tools.py     # Sleeper league/roster/draft/transactions + enrichment
│   └── ...                  # values, waivers, trade, injuries, coaching, cbs, ...
├── tests/                  # ~850 tests (unit; live tests gated behind --run-live)
├── evals/                  # 3-layer eval suite (see below)
├── docs/                   # This guide, DRAFT_DAY.md, research notes
├── Dockerfile · Taskfile.yml · pyproject.toml · requirements.lock
```

Design principles:
- **Single tool registry** — every tool is registered in `tool_registry.py`
  (functions in `nfl_mcp/tools/`); the server module stays thin. AGENT.md's
  tool index and counts are generated from it (`scripts/gen_agent_docs.py`,
  checked by `tests/test_agent_docs.py`).
- **ContextVar-based DB injection** — async-safe database access without a
  mutable global.
- **SQLite as cache only** — ephemeral, repopulates from APIs; no persistence
  required.

### Data sources (no paid key required to start)

| Source | Used for | Key? |
|---|---|---|
| **Sleeper** | Your live league: leagues, rosters, drafts, transactions, trending, NFL state, players map | No |
| **nflverse** | Real weekly player stats → defense-vs-position, offense strength, backtests | No |
| **ESPN** | News, teams, depth charts, injuries, standings, schedules, league leaders | No |
| **FantasyCalc** | Market-consensus player values (trades, draft board), format-aware | No |
| **CBS Sports** | Player news (HTML, first page), projections, expert picks | No |
| **NBC Sports / Rotoworld** | Player news (HTML, 10 s between pages per robots.txt; RSS as the fallback) | No |
| **Open-Meteo** | Per-game wind/precipitation/temperature (weather tool) | No |
| **The Odds API** | Live Vegas lines / implied totals | `ODDS_API_KEY` |

### Enrichment (opt-in via `NFL_MCP_ADVANCED_ENRICH=1`)

- **Schema v7 (additive):** `snap_pct` (+ `snap_pct_source`), `opponent`
  (+ `opponent_source`). Estimated snap% uses depth-chart heuristics
  (starter ≈ 70, #2 ≈ 45, others ≈ 15).
- **Schema v8:** `practice_status` (DNP/LP/FP/Full) with freshness fields,
  `usage_last_3_weeks` (targets/routes/rz_touches/snap_share averages),
  `usage_source`, and `usage_trend` (up/down/flat, 15% threshold).

### Robustness & snapshots

Robust endpoints (`get_rosters`, `get_transactions`, `get_matchups`) retry with
backoff and, on total failure, return the most recent cached snapshot with
`success=false` but usable data. Snapshot metadata: `retries_used`, `stale`,
`failure_reason`, `snapshot_fetched_at`, `snapshot_age_seconds` (present but
`null` on a fresh success). Snapshot writes skip a payload identical to the
newest one for its league(/week) (only its `fetched_at` is refreshed) and keep at
most 3 rows per key; schema v16 pruned the backlog to the newest row per key.

### Data layer: refresh, freshness, history (schema v17)

- **One refresh path.** `nfl_mcp/data_refresh.py` owns the fetch-and-write per
  feed (`injuries`, `practice`, `athletes`, `schedule`, `snaps`, `usage`,
  `accuracy`, `news`). The
  prefetch loop calls `run_scope` per scope on its cadence
  (`server._cycle_scopes`: practice not on Sundays ET, usage from week 2,
  athletes on `NFL_MCP_PREFETCH_ATHLETES_INTERVAL`, news every 45 min and
  every 15 min in the game-day windows: `server._news_due`); the `refresh_data` tool
  runs the same functions on demand. A scope held by one is `already_running`
  for the other.
- **Freshness.** `get_data_freshness()` reports `injuries`, `athletes`,
  `practice_status`, `schedule` (`schedule_games.updated_at`, NULL until the
  first fetch after the upgrade) and `snaps` (`player_week_stats.updated_at`);
  `/health` carries it as `database.data_freshness`.
- **Return dates.** `player_injuries.return_date` is ESPN's
  `details.returnDate`; `ros.expected_absence` uses it (never below a reserve
  list's minimum stint).
- **Practice snapshot dating.** NFL.com shows only the latest report and no
  date. A snapshot is dated by the clock (before 16:00 ET: yesterday),
  corrected against the stored days: a pre-cutoff page that differs from
  yesterday's stored report is today's (published early); a page identical to
  the last stored day is skipped; a page whose game is not the week's
  (schedule) or already played is skipped.
- **Signal history.** `practice_report_history` and `injury_news_history` are
  append-only, deduplicated on content (practice: player/day/status/source;
  news: a hash of player/text/date/source), and pruned by `prune_old_data`
  after `SIGNAL_HISTORY_DAYS` (365) but never inside the current season.
  `python -m evals.backtest.signal_history --db nfl_data.db --season 2026`
  backtests the practice and news multipliers from them (`--truth sleeper`
  scores against Sleeper's weekly stat lines, `--transitions` shows how a
  questionable player's first practice day ends); the 2023-25 counterpart
  that set the live values is `python -m evals.backtest.practice_backtest`.

### Weekly accuracy loop (schema v18)

- **Logged with signals.** `projection_log.signals` (JSON) keeps what was
  active on each pre-kickoff projection (`projection_store.signals_of`):
  projection source, ours and Sleeper's numbers, injury status, practice
  status/pattern, role trend, returning teammates, inherited volume, QB
  coupling multipliers, news flags, matchup tier.
- **Graded once final.** `projection_accuracy.grade_week` takes the *last*
  pre-kickoff row per (scoring, player) and the actual points in that scoring
  (Sleeper's `players_points` for a league that logged it, else the stat line
  from `v1/stats/nfl/regular/<season>/<week>` priced with the league's
  weights; no stat line = 0) plus a neutral half-PPR actual, into
  `projection_accuracy` (PK season/week/scoring/player; a regrade replaces).
  The prefetch loop runs scope `accuracy` from week 2: a week is graded once
  `last_completed_week` reaches it and regraded once 36 h after its last
  kickoff (stat corrections); `refresh_data(scope=["accuracy"])` on demand.
- **Read back.** `get_projection_accuracy(weeks, position, by_signal,
  league_id)`: MAE/bias (projected − actual) overall, per position, per
  projection source, model vs Sleeper vs blend on the same rows, per signal
  (with vs without), per week, and an interpretation. Projected-0/scored-0
  rows are excluded. `python -m evals.backtest.accuracy_report --db … [--grade]`
  prints the same as tables. Rows logged before v18 have no signals.
- **Signal review (schema v21).** `signal_review` reads the graded rows one
  signal at a time: realised ratio (Σactual / Σprojected) of the rows with
  it, relative to a baseline (healthy undesignated players for the
  injury/practice/gameday buckets, every other row with signals otherwise),
  with a 95% bootstrap interval (signal rows resampled 1000×, the baseline
  drawn from its delta-method SE), bias/MAE with vs without, for the week and
  cumulative, and the implied multiplier (current × relative) where the
  signal has one (`QUESTIONABLE_REALISED`, `DOUBTFUL_MULT`,
  `CONFIRMED_ACTIVE_REALISED`, or the mean role / QB / news multiplier the
  rows were logged with). Verdicts: `insufficient` (n < 10), `calibrated`
  (interval includes 1.0, or shift < 10%), `watch` (excludes 1.0 but n < 60
  or < 2 weeks: keep the value), `review` (worth a backtest of the weight).
  `signals_of` now also logs the multipliers actually applied
  (`practice_blend_mult`, `role_mult`, `injury_mult`, `news_model_mult`),
  `gameday_status`, `injury_exit`, `role_gain_priced` and the QB coupling's
  `qb_sit_weight` / `qb_sit_basis`. After grading, the `accuracy` scope stores
  each week's review in `signal_reviews` (season, week, scope); read back by
  `get_weekly_signal_review` and `get_weekly_retro(include_signal_review=True)`.

### Opponent projection: set lineup vs best lineup

The briefing, `analyze_lineup`'s risk block and `risk_mode` compute P(win)
against the opponent's **set** starters (Sleeper's matchup `starters`, read
through `set_starters`), with each starter whose game has kicked off at his
actual points (`game_clock.settle`). `opponent_lineup.assess_opponent_lineup`
also projects his bench and fills his best legal lineup (locked starters stay
in their slot; bench players whose game started cannot come in): reported as
`opponent_best_lineup_points` with `win_probability_if_opponent_fixes_lineup`,
and the set starters that cost him points as `opponent_lineup_issues` (empty
slot, bye, Out/inactive, Doubtful, unprojectable, projected 0). Without this a
lineup fix by the opponent read as an unexplained jump: VLBG week 5 2026 went
53.7 → 80.0 overnight when he replaced Lamar Jackson and Saquon Barkley (both
Out, 0) and Kyle Monangai with Aaron Rodgers, Tony Pollard and Keon Coleman.
`get_win_probability_lineup` takes an optional `opponent_bench` for the same
figure and counts an opponent's `actual_points` once his game has kicked off.

### Weekly projections (Sleeper-first)

Every tool that projects a week — `project_players`, start/sit,
`analyze_lineup`, the briefing, waiver targets, trade tools, ROS's current
week — goes through one path, `ProjectionEngine.project_many`, so the same
player gets the same number everywhere:

```
projected_points = 0.25 × model_projection + 0.75 × sleeper_projection
model_projection = regressed_rate(opportunity, rank_bucket, games)   # k = 2
                   × matchup × Vegas environment × usage × injury/practice
```

- `sleeper_projection` is Sleeper's projected stat line priced with the
  league's `ScoringModel` (`sleeper_projections.price_stats`).
- Byes and Out are 0. Questionable with a reported practice week is priced on
  both shares at what such players scored in 2023-25
  (`evals/backtest/practice_backtest.py`, nflverse injury reports): full
  Friday 0.97, limited 0.72, DNP week 0.54, a single DNP so far 0.78 of a
  healthy week — ours takes that share (`QUESTIONABLE_BY_PRACTICE`), Sleeper's
  that share over its own ~0.92 shading (`PRACTICE_BLEND_MULT`); without a
  report ours takes 0.9. Doubtful is capped at 35% of the healthier reading
  (the backtest has 1 of 60 relevant doubtful players playing — a candidate
  for a lower cap).
- A gained role is priced only for a back whose gain held two games and that
  no teammate's absence explains (`role_gain`, ×(1 + 0.1 × volume-share
  gain) on this week's Sleeper share; `evals/backtest/trend_calibration.py`). A player Sleeper lists without points (benched,
  inactive) projects 0 — but only when Sleeper has published his team.
- No Sleeper number (outage, off-season, unlisted player): the model alone,
  `projection_source: "model_only"` plus a warning. Each projection carries
  `model_projection`, `sleeper_projection`, `blend_weights` and
  `projection_source` (`sleeper_blend` / `model_only` / `bye`); floor and
  ceiling are `mean × (1 ± volatility)` around the blend, calibrated to ~68%.
- Streaming blends each week's K/DEF schedule projection with Sleeper's team
  K/DEF the same way.
- **ROS later weeks** blend the same way with Sleeper's projection *for that
  week* (`ros.ROS_MODEL_WEIGHT` = 0.25 ours; Sleeper publishes every week of
  the season). Fetched in parallel (6 at a time) for up to
  `ROS_SLEEPER_WEEKS_AHEAD` weeks and cached 12 h per week
  (`sleeper_projections.fetch_weeks`; an empty week is not re-asked for 30
  min). Ours keeps the matchup, returning-teammate deflation and inherited
  volume; Sleeper's share takes the role multiplier and, through the
  starter's absence, the backup-QB multiplier. Our injury window is zero
  whatever Sleeper says; after it a hurt player Sleeper does not project
  stays 0 until the next week it does (its return timeline), and one it
  never projects again is priced on the model alone; a healthy unprojected
  player keeps 0.25 of ours. Each player has `ros_source`
  (`sleeper_blend` / `model` / `mixed`) and `weekly[].source`. No
  point-in-time history of Sleeper's look-ahead numbers exists, so
  `evals/backtest/ros_sleeper_backtest.py` brackets it (2023-25, as of weeks
  4-10, per-game rate MAE): model 2.79, with Sleeper's week-W line as a
  flat stand-in (leak-free lower bound) 2.69, with each later week's own
  pre-game line (upper bound, leaky) 2.04. Cost: ~+0.9 s on a cold Sleeper
  cache, ~+0.3 s warm, for a 12-team league pool.
- The weight is reproducible: `python -m evals.backtest.sleeper_blend`
  (fetches and caches Sleeper's projection history on first run).
- **Quarterback coupling** (`qb_coupling`): a WR whose starting QB (top QB by
  market rank) is Out / IR / suspended takes a multiplier by the backup's
  tier — low 0.87, mid 0.90, starter-grade 1.0; Doubtful or Questionable
  with a DNP week at 75% of it, Questionable at 40% (limited Friday 45%, full
  0%: the share of such starters who sat in 2023-25) — on
  Sleeper's share (its line does not react to a backup) and, scaled by the
  share of his trailing games the starter played, on ours. Tight ends are
  flagged, not cut (they gained with a backup in the backtest). A QB whose
  top-two pass catchers are Out/Doubtful gets `teammate_context` and −5
  confidence, no multiplier (no effect in the backtest). Fields:
  `qb_context`, `teammate_context`, `breakdown.qb_model_mult` /
  `qb_sleeper_mult`; ROS keeps the model multiplier for the starter's
  expected absence. `--qb-coupling` on the backtest: affected WR blend MAE
  5.103 → 4.887.
- **Player news** (`news_sources`, schema v19 `player_news` +
  `news_fetch_state`): ESPN's fantasy player feed (RotoWire notes, JSON,
  queried by ESPN athlete id from the 32 team rosters, 20 ids per request),
  NBC Sports / Rotoworld (HTML, 10 s between pages per robots.txt) and CBS
  (HTML, first page). Items map to the Sleeper id via Sleeper's `espn_id`,
  else exact name + team (+ position for a shared name; never a same-name
  player at another position), are deduplicated per source on content and
  kept a season. `get_player_news` merges them per player (near-duplicates
  across sources are one entry). Rejected: ESPN league news (articles),
  ESPN core athlete notes (404), RotoWire RSS (5 items, ESPN's text),
  FantasyPros (no news RSS, `/api/` disallowed), Sleeper (no news endpoint),
  NBC's feeds as the primary (the Atom feed is empty, the RSS has ten items
  of headline + one line with no analysis or team; `/api/` and GraphQL are
  disallowed) -- the RSS is the fallback when the HTML parses to nothing.
- **News source health** (schema v20, `news_fetch_state`): every selector
  of the HTML parsers is in one table (`NBC_SELECTORS`, `CBS_SELECTORS`,
  fallbacks after the primary). Each fetch is `ok`, `degraded` (a fallback
  selector or the RSS feed was needed, fewer than half of a page's ten
  items parsed, some requests failed) or `failing` (an error, or a 200
  page that parsed to nothing). A failing source waits 30 min, doubling to
  12 h (stored: a restart keeps it) before the next probe; the others always
  run. Reported in `GET /health` (`data_freshness.news.sources`,
  `warnings`), `data_freshness.news` of every tool that returns it
  (briefing, waivers, trades, `refresh_data`), the `refresh_data` news
  scope (`sources[*].health`, `warnings`) and `get_player_news`
  (`sources`, `warnings`). Contract tests hold trimmed copies of both pages
  (`tests/fixtures/news_html`).
- **News signals** (`news_signals`): a rule-based classifier over the stored
  report text (`player_injuries.injury_description` and every `player_news`
  item of the last 10 days, teammates' notes that name the player included;
  the same note from two sources read once) yields `news_flags` — `benched`
  (incl. lost work after a fumble), `committee`, `lead_role`,
  `limited_snaps`, `week_to_week`, `designated_to_return` (IR / PUP / NFI
  window opened or activated only), `practice_progress` (back at practice),
  `expected_to_play`, `unlikely_to_play`, `ruled_out`,
  `inactive_healthy_scratch` (reported only), and from a game in progress
  `returned_to_game` / `left_game` (no multiplier of their own: a return
  note from the team's last game clears the "Questionable" Sleeper set
  while he was questionable to return, see `injury_match.resolve_injury`) —
  each with the snippet, date, source, url and a recency weight (half-life 4 days,
  ignored after 10). One flag per player whatever the number of items; of
  the availability flags only those since the week rolled over (Tuesday)
  and only the newest one count (practice progress and healthy scratches
  are this week's too). A phrase inside a condition ("if Hall can't go,
  Allen would be the lead back", "if he's not cleared to play") is
  `conditional`: a conditional lead role counts at half weight, the other
  conditional flags not at all; a role named as a title ("bell-cow running
  back Jonathan Taylor") is the named player's. Measured on 326
  hand-labelled stored sentences (`tests/fixtures/news_labels.jsonl`,
  `python -m evals.news_classifier_eval [--split holdout] [--baseline
  old.py] [--errors]`): dev P/R 0.98 / 0.96 (the old classifier 0.55 /
  0.59), held out 1.00 / 0.33 -- precise, recall limited by phrasings the
  vocabulary lacks; thresholds in `tests/test_news_classifier_eval.py`.
  Benched / committee / limited snaps take a small multiplier (0.85 / 0.93 /
  0.90 at full weight, floor 0.80) on *our* share only — Sleeper's
  projections come from the writers of the blurbs — and only when
  `role_shift` has not already priced a lost role; lead role and expected
  to play add confidence. Not backtested (no history of the text). On
  projection and ROS rows; `news_signals.player_news(db, name, team)` for
  other modules. "Week-to-week" on an Out player is two games in ROS.
- **Role security** (`news_signals.role_security`, −2..+2 with reasons):
  role read + news + volume borrowed from an absent or returning teammate.
  `get_waiver_targets` ranks by `rank_score = upgrade + 0.75 × score` (the
  verdict still rests on points) and drop candidates' keep score moves 0.08
  per unit, so a shrinking role surfaces as a drop.
- **Claims in the late-game plan** (`late_risk._weigh_claims`): a player on
  waivers whose claim lands before both kickoffs is priced as part of the
  plan for a starter with an availability question. If he is still
  unlocked when the starter's inactives come out, he is the fallback
  (`wait_points` with his projection). If he locks before them, he has to
  start outright and counts only when that beats keeping the starter by the
  swap margin. `gain` is what the claim adds to the recommendation without
  it. At `CLAIM_MARGIN` (0.5 points) or more the claim is the plan's first
  step and the recommendation is what remains if it loses.
  `get_waiver_targets` asks the same planner with the pool it has projected
  and lists those claims with the verdict `cover` (ranked by `upgrade +
  gain`; worth "medium" at a gain of 0.5 or more and "high" at 3.0 or more
  in `waiver_rules.horizon_worth`).

## Eval suite (`evals/`)

A three-layer suite that keeps the intelligence honest:

- **Layer A — accuracy backtest** (`evals/backtest/`): leak-free walk-forward
  backtest measuring whether projections beat a trailing-PPG baseline against
  real nflverse outcomes (MAE/RMSE/Spearman). Imports the live constants so it
  grades production. Scheduled, non-blocking `evals.yml`.
- **Layer B — data-source contracts** (`evals/contracts/`): a daily
  `contracts.yml` watchdog that asserts the fields we depend on (`sleeperId`,
  `off_snp`, `opponent_team`, …) still exist upstream.
- **Layer C — agent tool-routing** (`evals/agent/`): scenarios mapping realistic
  prompts to the tool(s) an assistant should call; offline guards run in CI.

The backtest's headline finding — that flat multipliers barely move accuracy —
is why new signals (e.g. weather) ship as standalone tools first and only enter
the projection formula after they earn it on the backtest.

## CI/CD

`.github/workflows/ci.yml`:
1. **Lint** — `ruff check .` (rules F/B/I) gates everything.
2. **Tests** — full suite on Python 3.11 & 3.12 with coverage.
3. **Docker** — builds the image on every run (validates the Dockerfile on PRs)
   and publishes to `ghcr.io/gtonic/nfl_mcp` on pushes to `main` and version tags.

Additional scheduled/on-demand workflows: `evals.yml`, `contracts.yml`,
`agent-evals.yml`.

## Rate limiting

Built-in per-endpoint outbound rate limiting (in-memory for development; use
Redis for production). Configurable via `rate_limits.default_requests_per_minute`
/ `NFL_MCP_RATE_LIMIT_DEFAULT`, with rate-limit status reporting.

Outbound requests are paced per host (`config._HOST_RATE_LIMITERS`), each
overridable with `NFL_MCP_<NAME>_RATE_LIMIT`. ESPN's core API
(`sports.core.api.espn.com`, limiter `espn_core`, 600/min) is separate from the
site API (`espn`, 120/min): an injury crawl is one request per listed report
(~1900), which at 120/min took 16–30 minutes. The crawl also seeds its
athlete-name cache from the stored injury reports, so a fresh process no longer
fetches an ESPN athlete page per report.

## Security

Input validation (SQL/XSS/command-injection/path-traversal detection), content
sanitization, parameterized SQL, request timeouts, and SSRF protection on
`crawl_url` (DNS-resolving private/link-local/metadata blocking + per-hop
redirect validation, ports 80/443 only, a 20 s total budget, and bounded
decompression so a gzip bomb cannot inflate past the byte cap). ESPN `$ref`
follow-up links are fetched over https and only on `*.espn.com`.

Transport: the server binds loopback by default and validates `Host`/`Origin`
on every request (DNS-rebinding guard, `NFL_MCP_ALLOWED_HOSTS` /
`NFL_MCP_ALLOWED_ORIGINS`). Auth is **opt-in** via `NFL_MCP_AUTH_TOKEN` (bearer
token on `/mcp`); set it before exposing the port beyond localhost, and put TLS
in front (reverse proxy) when crossing an untrusted network. Secrets
(`apiKey=`/`api_key=` query params, bearer tokens) are masked in logs.

Upstream politeness: `fetch_athletes` and `fetch_all_players(force_refresh=True)`
re-download at most every 6 h, `get_injury_report(use_cache=False)` re-crawls at
most every 15 min per team set (otherwise cached data plus a `note`), and
concurrent Vegas refreshes share one Odds API call. Full details and reporting
policy in [SECURITY.md](../SECURITY.md).

## Development

```bash
pytest -q                       # full unit suite (live API tests skipped)
pytest -q --run-live            # also run tests that hit real external APIs
pytest -q --cov=nfl_mcp --cov-report=term-missing
ruff check .                    # lint gate
```

Common Taskfile targets: `task install`, `task test`, `task run`, `task build`,
`task run-docker`, `task health-check`, `task clean` (`task --list` for all).
