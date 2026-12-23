"""
Transparent weekly fantasy point projections — Sleeper-first.

The weekly number is a blend (``sleeper_projections.blend``):

    projected = 0.25 × model_projection + 0.75 × Sleeper's projection

where Sleeper's projected stat line is priced in the league's scoring, and
our own model is built from signals the server already has:

    model_projection = base                    # trailing opportunity regressed
                                               # toward the rank bucket
                     × matchup_multiplier      # defense vs position (matchup_tools)
                     × environment_multiplier  # Vegas implied team total
                     × usage_multiplier        # snap% / usage trend (rank bucket only)
                     × injury_multiplier       # availability

Two adjustments ride on Sleeper's share, because Sleeper's stat line is slow
to show them and charging only our quarter diluted them four times over:

    sleeper_share × role_multiplier     # a lost role (`role_shift`): the
                                        # model reweights its volume instead;
                                        # a back's gained role no teammate's
                                        # absence explains (`role_gain`)
                  × practice_blend_mult # a questionable player's practice
                                        # week; the model's share already
                                        # carries it in injury_mult

A teammate ahead of him who missed games and is back (or due back) takes his
inflated weeks out of the opportunity base (``returning_teammates``,
``deflated_volume``); ROS prices the deflated rate from the teammate's
expected return.

Two more ride on the blend once every player is projected
(``_attach_context``):

    sleeper_share × qb sleeper_mult     # a WR whose starting QB is Out
    model_share   × qb model_mult       # (`qb_coupling`, ``qb_context``);
                  × news model_mult     # benched / committee / limited
                                        # snaps in the report text
                                        # (`news_signals`, ``news_flags``)

The QB coupling is on both shares (Sleeper's stat line does not react to a
backup quarterback); the news only on ours (Sleeper's projections are
written by the same people as the blurbs). A QB whose top pass catchers are
out gets ``teammate_context`` and a confidence cut, not a multiplier.

Last, the blend is calibrated (``calibration``): one shrunk multiplier per
position x tier (his rank in Sleeper's week), fitted on the season's graded
weeks and left at 1.0 wherever the held-out weeks did not improve
(``breakdown.calibration_mult``, ``calibration_tier``).

Without a Sleeper projection for the player (an outage, the off-season, a
player it does not list) the model alone is used, labelled
``projection_source: "model_only"`` with a warning. Byes and Out are zero
either way. Every factor is reported in a `breakdown` so the number is
explainable, and a `confidence` reflects how many real signals were
available. No API key needed (Sleeper + FantasyCalc + ESPN); Vegas is
optional (ODDS_API_KEY improves it).

`scoring` sets the points scale, not just which market values are consulted:
both baselines are rebased to the league's per-reception value, so a half-PPR
league gets half-PPR points and the receiver-vs-runner ordering that follows
from them. Given the league's full settings (a ``scoring_settings`` dict, a
``scoring.LeagueScoring`` or ``league_id`` on the tools) every other stat is
priced too: the opportunity base on the player's own stat lines, the rank
buckets on a typical line for the position, K and DEF through the league's
distance and points-allowed tiers. Reported as `scoring_used`.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from . import calibration, news_signals, opportunity_tools, qb_coupling, role_shift, usage_trends
from .errors import ErrorType, create_error_response, create_success_response, handle_http_errors
from .matchup_tools import get_defense_analyzer, matchup_ratio
from .opportunity import DEFAULT_LOOKBACK, QB_LOOKBACK
from .player_values import get_values_service
from .ros import PRIOR_GAMES, SEASON_ENDING_WEEKS, regressed_rate
from .scoring import ScoringModel, league_scoring, resolve_scoring
from .teams import normalize_team
from .vegas_tools import get_vegas_analyzer
from .weather_tools import weather_multiplier
from .week_context import BYE, bye_check, resolve_season_week, week_schedule

logger = logging.getLogger(__name__)

VBD_POSITIONS = {"QB", "RB", "WR", "TE"}


# Share of a full-PPR baseline that *is* the per-reception bonus, by position —
# i.e. receptions per game divided by PPR points per game (a WR averaging 14.5
# PPR points catches roughly 5 balls). Removing `(1 - ppr) × share` rebases the
# bucket from full PPR to the league's actual reception value. Measured on
# 2023-24 nflverse weekly lines by `evals/backtest/bucket_calibration.py`, which
# also checks the rebased half-PPR buckets against half-PPR actuals.
_RECEPTION_SHARE = {"WR": 0.35, "TE": 0.41, "RB": 0.21, "QB": 0.0, "K": 0.0,
                    "DST": 0.0, "DEF": 0.0}

# Rank buckets: ``(last positional rank in the tier, full-PPR points per game
# played)``; the final ``None`` tier covers every deeper and unranked player.
# Calibrated by `evals/backtest/bucket_calibration.py` (2023-24; a player's
# previous-season rank by points per game stands in for his market rank; mean
# over the games he played, at least four). The WR and TE tiers used to read
# low — WR37-48 priced at 7.5 scored 10.0, TE13-20 at 6.5 scored 8.2 — which is
# what the ROS-only `PRIOR_SCALE` had compensated for. The top tiers (at most
# ten players over two seasons) keep their market-informed values: last
# season's rank is a weaker ranking than the market's and regresses them. QB
# 4-12 came down a point once truth was priced in the projection's own scoring
# (2023-25, INT -1 rather than nflverse's -2): QB4-8 scored 18.0 per game over
# the rest of the season, QB9-12 16.9. QB21+ stays: last season's QB21+ by
# points per game are mostly backups, the market's QB21-32 are starters, so
# the proxy does not carry over there.
_RANK_BUCKETS: dict[str, tuple[tuple[int | None, float], ...]] = {
    "QB": ((3, 22.0), (8, 19.0), (12, 17.0), (20, 16.0), (None, 14.0)),
    "RB": ((3, 19.0), (8, 16.0), (15, 14.0), (24, 12.5), (36, 10.0), (60, 7.5), (None, 5.5)),
    "WR": ((5, 18.0), (12, 17.0), (24, 13.0), (36, 12.0), (48, 10.0), (72, 7.0), (None, 5.5)),
    "TE": ((3, 14.0), (6, 12.0), (12, 10.5), (20, 8.5), (32, 7.0), (None, 4.5)),
}
_FLAT_BASE = {"K": 8.0, "DST": 7.0, "DEF": 7.0}


def rank_bucket(position: str, pos_rank: int | None) -> float:
    """Full-PPR points per game for a positional rank (see `_RANK_BUCKETS`)."""
    p = (position or "").upper()
    tiers = _RANK_BUCKETS.get(p)
    if tiers is None:
        return _FLAT_BASE.get(p, 8.0)
    r = pos_rank if (isinstance(pos_rank, int) and pos_rank > 0) else None
    for last, ppg in tiers:
        if last is None or (r is not None and r <= last):
            return ppg
    return tiers[-1][1]


def base_ppg(position: str, pos_rank: int | None, ppr: float = 1.0,
             scoring: ScoringModel | None = None) -> float:
    """Baseline points/game from a player's positional rank.

    Buckets are full-PPR and then rebased to `ppr` (1.0 full, 0.5 half, 0.0
    standard). This is the fallback baseline — it is used before a player has
    enough games for the opportunity projection — so the rebasing is a
    position-average estimate rather than a per-player reception count.

    With a full `scoring` model the rest of the league's settings are added the
    same way: what they are worth on a typical week at the position, as a share
    of the bucket (a 0.5 TE premium adds ~20% to a TE; a 6-point passing TD
    ~16% to a QB). K and DST are not rebased here — see `defense_base` /
    `kicker_base` and the scales applied to them in `_project_one`.
    """
    p = (position or "").upper()
    full = rank_bucket(p, pos_rank)
    if scoring is not None:
        ppr = scoring.rec
    adjust = scoring.bucket_adjust(p) if scoring is not None else 0.0
    return round(full * (1.0 - (1.0 - ppr) * _RECEPTION_SHARE.get(p, 0.0) + adjust), 2)


# Tier -> baseline point-swing from an average matchup (before position scaling).
_MATCHUP_TIER_DEV = {"smash": 0.10, "favorable": 0.05, "neutral": 0.0,
                     "tough": -0.05, "elite": -0.10, "unknown": 0.0}
# How much each position's projection actually moves with matchup. Data-driven
# from evals/backtest (2023-24, n~5.2k): RB matchup matters most (full weight),
# TE half, QB a little, WR essentially not at all (talent dominates). A flat
# ±10% over-adjusted overall — see evals/README.md.
_MATCHUP_POS_STRENGTH = {"RB": 1.0, "TE": 0.5, "QB": 0.25, "WR": 0.0}
_DEFAULT_POS_STRENGTH = 0.3


def matchup_multiplier(position: str, tier: str) -> float:
    """Position-aware matchup multiplier (see evals/backtest for the tuning)."""
    dev = _MATCHUP_TIER_DEV.get(tier, 0.0)
    strength = _MATCHUP_POS_STRENGTH.get((position or "").upper(), _DEFAULT_POS_STRENGTH)
    return round(1.0 + strength * dev, 4)

# Strength of the continuous matchup factor per position: the multiplier is
# `1 + strength × (ratio − 1)`, with the ratio's deviation capped at ±30%.
# From evals/backtest on the opportunity base (2023 and 2024 each out of
# sample): RB moves most with the defense, QB and TE half, WR a little.
_MATCHUP_RATIO_STRENGTH = {"RB": 0.75, "QB": 0.5, "TE": 0.5, "WR": 0.25}
_MATCHUP_RATIO_CAP = 0.30


def matchup_factor(position: str, ratio: float) -> float:
    """Multiplier from a `matchup_tools.matchup_ratio` (1.0 = average defense)."""
    strength = _MATCHUP_RATIO_STRENGTH.get((position or "").upper(), 0.0)
    dev = max(-_MATCHUP_RATIO_CAP, min(_MATCHUP_RATIO_CAP, ratio - 1.0))
    return round(1.0 + strength * dev, 4)


def _ranking_entry(rankings: dict | None, position: str, opponent: str) -> dict | None:
    team = normalize_team(opponent) or (opponent or "").upper()
    for row in (rankings or {}).get(position) or []:
        if row.get("team") == team:
            return row
    return None


# Higher fantasy scoring variance = wider floor/ceiling band. floor/ceiling are
# `mean ± volatility·mean`, i.e. a ±1σ band under the Normal the win-probability
# optimizer assumes, so reality should land inside ~68% of the time.
#
# The hand-picked values once covered only 36% (evals/backtest/calibration.py).
# These are the widths that hit 68.3% coverage around the *blended* weekly
# projection per position (evals/backtest/sleeper_blend.py, 2023-25 weeks 3+,
# QB/RB/WR/TE n~8k; K 2025 n=415; DEF priced from nflverse team stats,
# n=1.3k). Around the model-only number the same widths cover 67-69%.
_VOLATILITY = {"QB": 0.47, "RB": 0.62, "WR": 0.68, "TE": 0.71,
               "K": 0.58, "DST": 0.78, "DEF": 0.78}


def _environment_mult(implied_total: float | None, is_fallback: bool) -> float:
    if is_fallback or implied_total is None:
        return 1.0
    if implied_total >= 28:
        return 1.08
    if implied_total >= 25:
        return 1.04
    if implied_total >= 21:
        return 1.0
    if implied_total >= 18:
        return 0.96
    return 0.92


DEFENSE_POSITIONS = {"DST", "DEF"}

# Defense scoring is dominated by how little the *opponent* is expected to
# score: sacks, turnovers and a shutout bonus all track a bad offensive day.
# Points are the projection itself rather than a multiplier, because a flat
# 7.0 baseline scaled by the defense's own team total — which is what the
# generic path did — has the causality backwards.
def defense_base(opponent_implied_total: float | None) -> float:
    """Expected fantasy points for a team defense, from the opponent's total."""
    if opponent_implied_total is None:
        return 7.0
    if opponent_implied_total <= 16:
        return 11.0
    if opponent_implied_total <= 19:
        return 9.5
    if opponent_implied_total <= 22:
        return 8.0
    if opponent_implied_total <= 25:
        return 6.5
    if opponent_implied_total <= 28:
        return 5.0
    return 3.5


def kicker_base(implied_total: float | None) -> float:
    """Expected fantasy points for a kicker, from his own team's total.

    Rises with scoring and flattens from 21 up: a team expected to score 30 is
    trading field goals for touchdowns. The tiers are the mean kicker score
    per implied-total band (2025, Sleeper default scoring, n=543): 6.2 / 7.9 /
    8.7 / 8.6 / 8.8 below 18 / 18-21 / 21-24 / 24-28 / 28+. The old 9.5 peak
    at 24-28 was not in the data.
    """
    if implied_total is None:
        return 8.0
    if implied_total >= 28:
        return 8.8
    if implied_total >= 21:
        return 8.7
    if implied_total >= 18:
        return 7.9
    return 6.2


def _usage_mult(snap_pct: float | None, usage_trend: str | None) -> float:
    mult = 1.0
    if snap_pct:
        if snap_pct >= 80:
            mult *= 1.05
        elif snap_pct < 40:
            mult *= 0.92
    t = (usage_trend or "").lower()
    if t in ("up", "upward"):
        mult *= 1.05
    elif t in ("down", "downward"):
        mult *= 0.95
    return mult


# The status vocabulary lives in `injury_status` (Sleeper short codes, ESPN
# long forms and practice codes onto one table); this is its projection view.
UNCERTAIN_MULT = 0.95


def availability(status: str | None) -> str:
    """Classify a status: healthy, out, doubtful, questionable, uncertain or
    unrecognised.

    One vocabulary for both the projection multiplier and the start/sit health
    score, so the two cannot disagree about whether a player plays — they did:
    `Inactive` and `Reserve` projected at 0.9 and scored a perfect health 100.
    """
    from . import injury_status
    return injury_status.availability(status)


# How a questionable tag plays out depends on the week's practice. Measured,
# not guessed: `evals/backtest/practice_backtest.py` joins every official
# report of 2023-25 (nflverse `injuries`: the designation and the *last*
# practice day of the week) to the walk-forward backtest rows -- a relevant
# player whose team played without him scores 0 -- and reads what share of a
# healthy projection each bucket really scored (actual / our model, which
# reads no injury information, over the same ratio for players not on the
# report; 95% bootstrap intervals):
#
#   Q + FP   n=103  played 86%  0.96 [0.80, 1.11]
#   Q + LP   n=378  played 66%  0.72 [0.65, 0.81]   (0.69 / 0.73 / 0.76 by season)
#   Q + DNP  n=87   played 56%  0.54 [0.41, 0.69]
#
# A questionable player who suits up costs little (Q+LP who played: 0.95);
# the price is the third who do not. The old values (LP 0.90 on the model
# share, nothing on Sleeper's) put a Q+LP week at ~0.92 of healthy against a
# realised 0.72. A single DNP so far (the Wednesday report) is the mix of how
# such weeks end -- 2026 weeks 3-4, questionable players whose first day was
# DNP (n=35): DNP 14%, LP 51%, FP/REST 35% -> 0.78. The live 2026 history
# (`signal_history.py --truth sleeper`, weeks 3-4, n=18) agrees in direction:
# questionable players scored 0.45 [0.21, 0.74] of their trailing rate.
# The value is the expected share of a healthy week, *before* inactives; a
# player confirmed active on game day is priced by `CONFIRMED_ACTIVE_REALISED`.
# With no practice line, all questionable players (n=583): 0.736 [0.676,
# 0.800] -- ``NONE``, the same value as `injury_status.QUESTIONABLE_MULT`.
QUESTIONABLE_REALISED = {"FP": 0.97, "REST": 0.97, "LP": 0.72, "DNP": 0.54,
                         "DNP_SINGLE": 0.78, "NONE": 0.74}
# Our model share reads no injury information: it takes the realised share
# whole. Keyed by the latest practice day; with no report the flat
# `injury_status.QUESTIONABLE_MULT` of `_injury_mult` (``NONE``) stands.
QUESTIONABLE_BY_PRACTICE = {k: QUESTIONABLE_REALISED[k] for k in ("FP", "REST", "LP", "DNP")}

# Once the gameday inactives are out (~90 minutes before kickoff,
# `gameday_inactives`), the "might sit" part of a questionable or doubtful
# discount is settled. A player confirmed active is priced on what such a
# player scores *when he plays* -- 2023-25 (`practice_backtest.py`, "given he
# played": the bucket's actual/model over the same ratio for unreported
# players who played; 95% bootstrap intervals):
#
#   Q + FP   n=89   0.924 [0.803, 1.063]
#   Q + LP   n=249  0.947 [0.869, 1.028]
#   Q + DNP  n=49   0.819 [0.670, 0.972]   (a DNP week: he plays hurt)
#   Q, all   n=398  0.924 [0.866, 0.986]   (no practice line / one DNP so far)
#
# Doubtful players who played: 1 of 60, nothing to measure; priced like the
# DNP week. Never below the pre-inactives value (an FP week stays 0.97: being
# confirmed cannot make him worth less). An officially Inactive player is 0.
CONFIRMED_ACTIVE_REALISED = {"LP": 0.95, "DNP": 0.82, "NONE": 0.92}


# The same practice week on Sleeper's share of the blend. Sleeper's pre-game
# projection already shades a questionable player a little -- 2026 week 5
# against week 4, questionable 0.91 vs healthy 0.98 of the week before (n=27):
# ~0.92 -- and does not read the practice report, so its share takes the
# realised share over that (capped at 1.0): a DNP week puts the blend at
# ~0.55 of healthy, an LP week at ~0.72, as measured. A single DNP so far is
# weaker evidence (most practise later in the week) than DNP on two or more
# days. A questionable tag with no practice line (``NONE``) is the mix of
# all of them, on both shares: the model's flat `_injury_mult` and Sleeper's
# 0.74 / 0.92, so the blend lands at ~0.74 rather than the 0.92 it used to.
# Every reported practice row is kept in `practice_report_history` (schema v17);
# re-calibrate with `python -m evals.backtest.practice_backtest` (2023-25) and
# `python -m evals.backtest.signal_history --truth sleeper --transitions`.
SLEEPER_QUESTIONABLE_PRICED = 0.92
PRACTICE_BLEND_MULT = {k: round(min(1.0, QUESTIONABLE_REALISED[k] / SLEEPER_QUESTIONABLE_PRICED), 2)
                       for k in ("DNP_SINGLE", "DNP", "LP", "NONE")}


def _practice_days(pattern: str | None) -> list[str]:
    return [d.strip().upper() for d in (pattern or "").split("-") if d.strip()]


def _latest_practice(practice_status: str | None, days: list[str]) -> str:
    latest = (practice_status or (days[-1] if days else "")).strip().upper()
    if latest and latest not in QUESTIONABLE_BY_PRACTICE:
        # A caller's spelling ("limited", "Did Not Participate In Practice").
        from .practice_reports import normalize_practice
        latest = normalize_practice(latest) or ""
    return latest


def practice_blend_mult(status: str | None, practice_status: str | None,
                        pattern: str | None = None) -> float:
    """Multiplier on Sleeper's share of the blend for a questionable player's
    reported practice week (see `PRACTICE_BLEND_MULT`; ``NONE`` without a
    practice line). 1.0 for a full / rest latest day or any other status."""
    if availability(status) != "questionable":
        return 1.0
    days = _practice_days(pattern)
    latest = _latest_practice(practice_status, days)
    if latest == "DNP":
        return PRACTICE_BLEND_MULT["DNP" if len(days) >= 2 else "DNP_SINGLE"]
    if latest == "LP":
        return PRACTICE_BLEND_MULT["LP"]
    if latest in QUESTIONABLE_BY_PRACTICE:  # FP / REST
        return 1.0
    return PRACTICE_BLEND_MULT["NONE"]


def confirmed_active_mult(status: str | None, practice_status: str | None,
                          pattern: str | None = None) -> float:
    """The model share's multiplier for a player confirmed active at gameday
    inactives (see `CONFIRMED_ACTIVE_REALISED`).

    Healthy stays 1.0. Questionable: the played-only share by practice week
    (a DNP week 0.82, a limited latest day 0.95, else 0.92), never below the
    pre-inactives value. Doubtful, Out (a stale tag the note overrides),
    unknown or unrecognised: the DNP-week value, or their own if higher.
    """
    base = practice_adjusted_mult(status, practice_status, pattern)
    kind = availability(status)
    if kind == "healthy":
        return 1.0
    if kind != "questionable":
        return max(base, CONFIRMED_ACTIVE_REALISED["DNP"])
    days = _practice_days(pattern)
    practice = _latest_practice(practice_status, [] if practice_status else days)
    if practice == "DNP" and len(days) >= 2:
        key = "DNP"
    elif practice == "LP":
        key = "LP"
    else:
        key = "NONE"
    return max(base, CONFIRMED_ACTIVE_REALISED[key])


def confirmed_active_blend_mult(status: str | None, practice_status: str | None,
                                pattern: str | None = None) -> float:
    """Sleeper's share for a player confirmed active: its own questionable
    shading (`SLEEPER_QUESTIONABLE_PRICED`) taken out against the played-only
    share, capped at 1.0 -- in place of `practice_blend_mult`."""
    if availability(status) == "healthy":
        return 1.0
    played = confirmed_active_mult(status, practice_status, pattern)
    return round(min(1.0, played / SLEEPER_QUESTIONABLE_PRICED), 2)


def practice_adjusted_mult(status: str | None, practice_status: str | None,
                           pattern: str | None = None) -> float:
    """``_injury_mult`` refined by the reported practice week (latest day,
    and with `pattern` a single DNP so far told from a DNP week).

    Only a questionable designation moves: Out stays 0, a healthy player with
    a DNP (often rest before the designations are set) stays 1.0.
    """
    base = _injury_mult(status)
    if availability(status) != "questionable":
        return base
    days = _practice_days(pattern)
    practice = _latest_practice(practice_status, [] if practice_status else days)
    if practice == "DNP" and len(days) < 2:
        # One DNP so far (or no pattern to tell): as on Sleeper's share.
        return QUESTIONABLE_REALISED["DNP_SINGLE"]
    if practice in QUESTIONABLE_BY_PRACTICE:
        return QUESTIONABLE_BY_PRACTICE[practice]
    return base


def _injury_mult(status: str | None) -> float:
    """Availability multiplier for a status string.

    An unrecognised *non-empty* status is treated as questionable rather than
    healthy. Sleeper only populates `injury_status` when something is wrong, so
    "a designation exists that we do not know" is evidence against the player,
    not evidence for him — and defaulting to 1.0 is what let `Sus` and `NA`
    project at full points. New upstream codes now degrade safely and noisily
    instead of silently.
    """
    from .injury_status import DOUBTFUL_MULT, QUESTIONABLE_MULT
    kind = availability(status)
    if kind == "healthy":
        return 1.0
    if kind == "out":
        return 0.0
    if kind == "doubtful":
        return DOUBTFUL_MULT
    if kind == "questionable":
        return QUESTIONABLE_MULT
    if kind == "uncertain":
        return UNCERTAIN_MULT
    logger.warning(
        f"unrecognised injury status {status!r} — treating as questionable "
        f"({QUESTIONABLE_MULT}). Add it to the status tables in injury_status.py."
    )
    return QUESTIONABLE_MULT


def _absence_detail(status_of, name: str, team: str, week: int | None = None) -> dict:
    """What ROS needs to price an absent starter (``ros.expected_absence``):
    his status plus, when the lookup has them, the report text, return date
    and reserve placement date. The status alone gave a starter out with a
    season-ending ACL note a one-week absence."""
    detail = getattr(status_of, "detail", None)
    extra = detail(name, team) if callable(detail) else None
    out = {"status": status_of(name, team), **(extra or {})}
    # The length the news states ("a six-week recovery", "placed on IR"):
    # `ros.expected_absence` uses it where there is no return date.
    news = getattr(status_of, "news", None)
    if news:
        weeks, why = news_signals.absence_weeks(news_signals.signals_for(news, name, team),
                                                season_week=week)
        if weeks:
            out.update(news_weeks=weeks, news_reason=why)
    return out


def _report_absence(row: dict | None, db) -> dict:
    """``{description, return_date, placed_on}`` from a stored report row."""
    if not row:
        return {}
    from .ros import is_reserve, reserve_since
    out = {
        "description": " ".join(str(x) for x in (row.get("injury_description"),
                                                  row.get("game_status")) if x) or None,
        "return_date": row.get("return_date"),
        # ESPN's list designation ("PUP-R" under an "Out" status).
        "game_status": row.get("game_status"),
    }
    if (db is not None and row.get("player_id") and hasattr(db, "get_injury_history")
            and (is_reserve(row.get("injury_status")) or is_reserve(row.get("game_status")))):
        try:
            placed = reserve_since(db.get_injury_history(str(row["player_id"]), limit=50))
            out["placed_on"] = placed.isoformat() if placed else None
        except Exception as e:
            logger.debug(f"injury history unavailable for {row.get('player_name')}: {e}")
    return {k: v for k, v in out.items() if v}


def _depth_map(values_index: dict) -> dict[tuple[str, str], list[dict]]:
    """``{(team, position): [entries, best first]}`` from the market values.

    Market rank is the only league-wide depth signal available here — the ESPN
    depth chart is a separate fetch per team, and an unavailable starter is
    almost always the higher-valued player anyway.
    """
    depth: dict[tuple[str, str], list[dict]] = {}
    for entry in (values_index or {}).get("list", []) or []:
        team = normalize_team(entry.get("team")) or (entry.get("team") or "").upper()
        position = (entry.get("position") or "").upper()
        if not team or not position:
            continue
        depth.setdefault((team, position), []).append(entry)
    for entries in depth.values():
        entries.sort(key=lambda e: e.get("position_rank") or 999)
    return depth


# A teammate whose availability multiplier is at or below this leaves his volume
# to the others: Out, and Doubtful (1 of 60 played, see `QUESTIONABLE_REALISED`).
PRESUMED_OUT_MULT = 0.05


def _starters_ahead(
    depth: dict[tuple[str, str], list[dict]], team: str, position: str,
    pos_rank: int | None, status_of,
) -> list[str]:
    """Names of higher-valued teammates at this position who cannot play."""
    if pos_rank is None:
        return []
    out = []
    for entry in depth.get((team, position), []):
        rank = entry.get("position_rank") or 999
        if rank >= pos_rank:
            break
        name = entry.get("name")
        if name and _injury_mult(status_of(name, team)) <= PRESUMED_OUT_MULT:
            out.append(name)
    return out


# How an out starter's inherited volume is split among the available
# teammates below him at the position, next man up first. Normalized, so the
# group inherits `VACATED_VOLUME_SHARE` of it between them: every lower-ranked
# teammate used to take the full share, and a WR1 absence handed WR2-WR5 four
# targets each — sixteen targets that did not exist.
_HEIR_WEIGHTS = (1.0, 0.5, 0.25)


def _inherited_shares(
    depth: dict[tuple[str, str], list[dict]], team: str, position: str,
    pos_rank: int | None, out_players: list[str], status_of,
    share: float = opportunity_tools.VACATED_VOLUME_SHARE,
) -> dict[str, float]:
    """``{out starter: fraction of his volume this player inherits}``.

    The player (at `pos_rank`) is placed among the available teammates ranked
    below each out starter; his slice is his `_HEIR_WEIGHTS` weight over the
    group's total, so the slices of all heirs add up to `share`. Nothing past
    the last weighted heir, or when he is not in the depth list.
    """
    entries = depth.get((team, position), [])
    shares: dict[str, float] = {}
    for starter in out_players:
        top = next((e for e in entries if e.get("name") == starter), None)
        if top is None:
            continue
        top_rank = top.get("position_rank") or 999
        heirs = [e for e in entries
                 if (e.get("position_rank") or 999) > top_rank and e.get("name")
                 and _injury_mult(status_of(e["name"], team)) > PRESUMED_OUT_MULT][:len(_HEIR_WEIGHTS)]
        slot = next((i for i, e in enumerate(heirs) if e.get("position_rank") == pos_rank), None)
        if slot is None:
            continue
        weights = _HEIR_WEIGHTS[:len(heirs)]
        shares[starter] = share * weights[slot] / sum(weights)
    return shares


# A reserve-list teammate whose report says he is on his way back is expected
# within this many games, whatever the reserve minimum still says. "Activated"
# is deliberately not a cue: the reports say "won't be activated" as often.
DESIGNATED_RETURN_GAMES = 2
# Once a teammate is back, the share of the player's full trailing rate that
# is kept; the rest is the rate from the games they played together.
# Swept with `python -m evals.backtest.trend_calibration --only returning
# --cross-position` (2023-25, the teammate playing that week standing in for
# "back"; 1,974 player-weeks, a WR back for a TE and vice versa included as
# live). The weekly model's single-game MAE likes a small keep (0.2: 5.077 vs
# 5.098 at 0.5) but leaves those rows ~0.9 points low; the rest-of-season
# view -- the rate ROS prices every later week on and `value_trajectory`
# reads a sell-high from -- is best at 0.6 (MAE vs the next four games 3.468;
# 0.5: 3.470, 0.3: 3.492, 1.0: 3.535), where the rows' bias (-0.35) matches
# the model's overall (-0.40) and the predicted drop matches the realised
# one (next-4 vs trailing rate, against unaffected players: -10.7%; the
# deflation predicts -10.7% net of everyone's regression). The blend moves
# by <0.01 either way (Sleeper's share is untouched).
RETURNING_KEEP_WEIGHT = 0.6
# A teammate valued *below* him still counts as returning when, in the games
# they played together, he took at least this share of the player's volume:
# the market re-ranks a backup who has been starting (Warren RB17 over the
# Dowdle whose absence made him the starter, RB42), the volume split does not.
RETURNING_MIN_VOLUME_RATIO = 0.5


def _volume(g: dict) -> float:
    return (float(g.get("targets") or 0) + float(g.get("carries") or 0)
            + float(g.get("attempts") or 0))


def _shares_his_role(opp_index: dict, name: str, mate: str, week: int) -> bool:
    """Whether `mate` took `RETURNING_MIN_VOLUME_RATIO` of `name`'s volume in
    the games before `week` they both played."""
    mine = {g["week"]: g for g in opportunity_tools.prior_games(opp_index, name, week)}
    theirs = {g["week"]: g for g in opportunity_tools.prior_games(opp_index, mate, week)}
    together = mine.keys() & theirs.keys()
    his = sum(_volume(mine[w]) for w in together)
    return bool(together) and his > 0 and (
        sum(_volume(theirs[w]) for w in together) >= RETURNING_MIN_VOLUME_RATIO * his)
# "Designated to return", "practice window", "activated from IR" and a
# plain "returned to practice": the news classifier's designated_to_return
# and practice_progress phrases (`news_signals.RETURN_CUE_RE`). Read only for
# a teammate who is unavailable (Out / IR), where a return to practice is
# the window opening -- the classifier keeps the two flags apart because for
# a healthy-ish player it is not.
_DESIGNATED_RE = news_signals.RETURN_CUE_RE


def _teammate_return_games(status_of, name: str, team: str, week: int) -> int | None:
    """Games until an unavailable-or-doubtful teammate plays again; None when
    he is not coming back this season (or there is nothing to go on)."""
    from .ros import _starter_absence
    status = status_of(name, team)
    kind = availability(status)
    practice_of = getattr(status_of, "practice", None)
    practice = (practice_of(name, team) if callable(practice_of) else None) or ""
    if _injury_mult(status) != 0.0:
        # Questionable or better plays, unless he has not practised: a
        # doubtful or questionable-DNP teammate is due back next week.
        return 1 if kind == "doubtful" or (kind == "questionable" and practice == "DNP") else 0
    detail = _absence_detail(status_of, name, team, week)
    games = _starter_absence(detail, season_week=week)
    if _DESIGNATED_RE.search(str(detail.get("description") or "")):
        games = min(games, DESIGNATED_RETURN_GAMES)
    return None if games >= SEASON_ENDING_WEEKS else games


def _returning_teammates(
    depth: dict[tuple[str, str], list[dict]], team: str, position: str,
    pos_rank: int | None, value: float | None, status_of, opp_index: dict,
    name: str, week: int, played_weeks=None,
) -> list[dict]:
    """Higher-valued teammates who missed games of his trailing window and
    are back, or due back, from an absence that is not season-ending.

    The reverse of `_starters_ahead`: while the starter was out the backup's
    own trailing volume grew, and projecting it forward once the starter
    returns credits him with a role he no longer has. Teammates are the
    same depth ranking (`_depth_map`) -- those ranked ahead of him, and those
    behind who shared his role when both played (`RETURNING_MIN_VOLUME_RATIO`)
    -- plus, for a receiver or tight end, the other pass-catching position's
    teammates valued above him: a WR1's targets went to the tight end too.
    A week counts as missed when the teammate has no stat line for it
    (nflverse) and no offensive snaps (Sleeper, through
    `played_weeks(player_id)` when given).

    Each entry: ``{name, status, missed_weeks, games_until_return,
    expected_return_week}`` (return week ignores byes). A teammate who is out
    now counts only while his absence runs through the player's latest game:
    a fresh absence is priced as vacated volume instead.
    """
    if pos_rank is None or not opp_index or not name:
        return []
    lookback = QB_LOOKBACK if position == "QB" else DEFAULT_LOOKBACK
    window = [g["week"] for g in opportunity_tools.prior_games(opp_index, name, week)[-lookback:]]
    if not window:
        return []
    candidates = [e for e in depth.get((team, position), [])
                  if (e.get("position_rank") or 999) < pos_rank
                  or (e.get("name") and _shares_his_role(opp_index, name, e["name"], week))]
    other = {"WR": "TE", "TE": "WR"}.get(position)
    if other and value:
        candidates += [e for e in depth.get((team, other), [])
                       if float(e.get("value") or 0) > float(value)]
    out = []
    for entry in candidates:
        mate = entry.get("name")
        if not mate or opportunity_tools.norm_name(mate) == opportunity_tools.norm_name(name):
            continue
        logged = opp_index.get(opportunity_tools.norm_name(mate)) or {}
        played = {g["week"] for g in logged.get("games", [])}
        if callable(played_weeks):
            played |= played_weeks(entry.get("player_id"))
        missed = [w for w in window if w not in played]
        status = status_of(mate, team)
        # Without a single game and without a report he is not a starter
        # coming back: a rookie who never got on the field, a camp body.
        if not missed or (not played and not status):
            continue
        games = _teammate_return_games(status_of, mate, team, week)
        if games is None or (games > 0 and missed[-1] != window[-1]):
            continue
        out.append({"name": mate, "status": status, "missed_weeks": missed,
                    "games_until_return": games, "expected_return_week": week + games})
    return out


def _gain_explained_by_absence(
    depth: dict[tuple[str, str], list[dict]], team: str, position: str,
    pos_rank: int | None, opp_index: dict, name: str, week: int,
    break_week: int | None, played_weeks=None,
) -> list[str] | None:
    """Teammates whose absence explains a gained role (`role_shift`'s
    ``role_up`` from `break_week`): same position, ranked ahead of him (any
    ranked teammate when he is unranked) or sharing his role when both played
    (`RETURNING_MIN_VOLUME_RATIO`), who played before the gain and missed at
    least one of its games -- whether or not he is back. Emanuel Wilson's
    carries share 31% -> 57% while Charbonnet and Price were out is their
    absence, not his role. The backtest's gate
    (``evals.backtest.sleeper_blend._absent_mates``). None without the
    data to tell (no logs, no gain weeks): not priced then either."""
    if not opp_index or not name or not week or not break_week:
        return None
    gain_weeks = [g["week"] for g in opportunity_tools.prior_games(opp_index, name, week)
                  if g["week"] >= break_week]
    if not gain_weeks:
        return None
    me = opportunity_tools.norm_name(name)
    out = []
    for entry in (depth or {}).get((team, position), []):
        mate = entry.get("name")
        if not mate or opportunity_tools.norm_name(mate) == me:
            continue
        rank = entry.get("position_rank")
        ahead = rank is not None and (pos_rank is None or rank < pos_rank)
        if not (ahead or _shares_his_role(opp_index, name, mate, week)):
            continue
        logged = opp_index.get(opportunity_tools.norm_name(mate)) or {}
        played = {g["week"] for g in logged.get("games", []) if g["week"] < week}
        if callable(played_weeks):
            played |= {w for w in played_weeks(entry.get("player_id")) if w < week}
        if not any(w < min(gain_weeks) for w in played):
            continue  # never on the field before it: a camp body, a rookie
        if any(w not in played for w in gain_weeks):
            out.append(mate)
    return out


def _role_gain(role: dict | None, explained_by: list[str] | None,
               returning: list[dict], starters_out: list[str]) -> dict | None:
    """``{multiplier, priced, explained_by}`` for a gained role with a
    candidate multiplier (``role_shift`` ``gain_multiplier``), else None.

    Priced only when nothing explains it: no teammate missed one of its games
    (`_gain_explained_by_absence`), none is back or due back
    (`returning_teammates`), none ahead of him is out now."""
    mult = float((role or {}).get("gain_multiplier") or 1.0)
    if (role or {}).get("role_trend") != "role_up" or mult <= 1.0:
        return None
    blockers = sorted(set(explained_by or []) | {r["name"] for r in returning or []}
                      | set(starters_out or []))
    priced = explained_by is not None and not blockers
    return {"multiplier": mult if priced else 1.0, "priced": priced,
            "explained_by": blockers}


def _volume_change(opp_index: dict, name: str, week: int, exclude: frozenset[int],
                   break_week: int | None, skip: frozenset[int] = frozenset()
                   ) -> dict[str, dict]:
    """``{field: {trailing, with_teammate}}`` for the volume a returning
    teammate's weeks inflated (only the fields that drop). `skip`: weeks left
    out of both (injury-shortened games)."""
    full = opportunity_tools.trailing_volume(opp_index, name, week, break_week=break_week,
                                             exclude_weeks=skip or None) or {}
    kept = opportunity_tools.trailing_volume(opp_index, name, week, exclude_weeks=exclude,
                                             break_week=break_week) or {}
    return {f: {"trailing": round(v, 2), "with_teammate": round(kept.get(f, 0.0), 2)}
            for f, v in full.items() if v - kept.get(f, 0.0) >= 0.05}


def projection_confidence(
    *,
    has_market: bool,
    base_source: str,
    usage_games: int = 0,
    volume_cv: float | None = None,
    has_real_usage: bool = False,
    vegas_real: bool = False,
    injury_mult: float = 1.0,
    inherits_volume: bool = False,
) -> int:
    """How much to trust a projection, 0-100.

    It used to count signals present and cap at 100, crediting an opportunity
    base twice (+20 as a "value" signal, +15 as "real usage"), so with Vegas on
    every skill player with two games of history scored 100 and the number
    ranked nothing. Now it measures what actually makes a weekly projection
    reliable: how many weeks of real usage back it, how steady that role is,
    whether the player's availability is in doubt, and whether the inputs are
    fallbacks (rank bucket, constant game environment).
    """
    conf = 45
    if has_market:
        conf += 10
    if base_source == "opportunity":
        # Two games (the minimum) is thin; a full six-game window is not.
        conf += 5 + 3 * min(max(usage_games, 0), 6)
    elif has_real_usage:
        conf += 8
    if vegas_real:
        conf += 10
    if volume_cv is not None:
        if volume_cv > 0.5:
            conf -= 10  # the role swings week to week
        elif volume_cv > 0.3:
            conf -= 5
    if inherits_volume:
        conf -= 8   # priced on an assumed share of a teammate's workload
    if 0.0 < injury_mult < 1.0:
        # Questionable (0.9) or doubtful (0.35): whether he plays is unknown.
        # An Out player projects to a certain zero, which is not uncertain.
        conf -= 10 if injury_mult >= 0.5 else 20
    return max(0, min(100, conf))


def _bye_projection(
    name: str | None, position: str, team: str, bye: dict, injury: dict,
) -> dict:
    """A zero projection for a player whose team has no game.

    Same shape as a priced projection so every consumer can read it, with
    `on_bye` set and the reason stated: a zero with no explanation reads as a
    bust, which is a different thing from a bye.
    """
    return {
        "player": name,
        "position": position,
        "team": team,
        "opponent": "BYE",
        "projected_points": 0.0,
        "floor": 0.0,
        "ceiling": 0.0,
        # Certain: a team without a game scores nothing.
        "confidence": 100,
        "confidence_level": "high",
        "matchup_tier": "bye",
        "implied_total": None,
        "opponent_implied_total": None,
        "vegas_active": False,
        "breakdown": {
            "base_ppg": 0.0,
            "base_source": "bye",
            "position_rank": None,
            "matchup_mult": 1.0,
            "matchup_ratio": None,
            "environment_mult": 1.0,
            "usage_mult": 1.0,
            "weather_mult": 1.0,
            "injury_mult": round(_injury_mult(injury.get("status")), 3),
            "starters_out_ahead": [],
            "vacated_volume": {},
        },
        "value_source": "bye",
        "injury_status": injury.get("status"),
        "injury_source": injury.get("source"),
        "on_bye": True,
        "bye_status": BYE,
        "bye_source": bye.get("source"),
        "bye_reason": bye.get("reason"),
    }


class ProjectionEngine:
    """Projects fantasy points by combining value, matchup, environment, usage."""

    def __init__(self, db=None):
        # Kept so teammate availability can be looked up: depth pricing needs
        # the status of players who are not on the roster being projected.
        self.db = db
        self.values = get_values_service(db)
        self.defense = get_defense_analyzer()
        self.vegas = get_vegas_analyzer()

    def _project_one(
        self, player: dict, values_index: dict, rankings: dict, lines: dict,
        opp_index: dict | None = None, week: int | None = None, ppr: float = 1.0,
        depth: dict | None = None, status_of=None, schedule: dict | None = None,
        scoring_model: ScoringModel | None = None, role: dict | None = None,
        played_weeks=None,
    ) -> dict:
        name = player.get("name") or player.get("player_name")
        position = (player.get("position") or "").upper()
        team = (player.get("team") or "").upper()
        # The depth map and the injury index are keyed by the canonical code:
        # Sleeper's WAS/JAC/LA missed both and never priced a vacated role.
        depth_team = normalize_team(team) or team
        player_id = player.get("player_id")
        usage = player.get("usage") or {}
        injury = player.get("injury") or {}
        # The league's full scoring; without one, Sleeper's defaults at `ppr`.
        model = scoring_model if scoring_model is not None else ScoringModel.preset(ppr)
        ppr = model.rec

        # 0) Does he have a game at all? A bye used to fall through every
        #    factor to neutral and project the full baseline.
        bye = bye_check(team, player.get("opponent"), schedule, week)
        if bye["status"] == BYE:
            return _bye_projection(name, position, team, bye, injury)
        opponent = bye["opponent"] or ""

        # 1) Baseline. Prefer the opportunity-based projection (backtested to beat
        #    rank-bucket PPG) when we have this player's trailing nflverse volume;
        #    otherwise fall back to the positional-rank baseline.
        market = self.values.lookup(values_index, player_id=player_id, name=name, position=position)
        pos_rank = (market or {}).get("position_rank")
        base = base_ppg(position, pos_rank, ppr, model)
        base_source = "rank_bucket"
        # A higher-valued teammate at the same position who cannot play frees up
        # volume. Only counts when he has *recent* volume to free: a starter who
        # has been out all season vacates nothing, because the backup's own
        # trailing numbers already describe him as the starter. That distinction
        # is what keeps this from inventing points out of an absence.
        starters_out: list[str] = []
        vacated: dict[str, float] = {}
        inherited_from: dict[str, dict] = {}
        own_base = None
        # The reverse: a higher-valued teammate who missed some of his recent
        # games and is back (or due back) left him volume that is not his to
        # keep. From the teammate's return -- this week, or his expected
        # return in ROS -- `1 - RETURNING_KEEP_WEIGHT` of his rate is from the
        # games they played together.
        returning: list[dict] = []
        if depth and status_of and team and opp_index and week and name:
            returning = _returning_teammates(
                depth, depth_team, position, pos_rank, (market or {}).get("value"),
                status_of, opp_index, name, week, played_weeks)
        # Out now, and out through his latest games: his trailing volume
        # already *is* the bigger role, and a share of the teammate's volume
        # on top of it counted the absence twice.
        ongoing = {r["name"] for r in returning if r["games_until_return"] > 0}
        returning_seen = list(returning)  # before "never a lift" below drops any
        if depth and status_of and team and opp_index and week:
            starters_out = _starters_ahead(depth, depth_team, position, pos_rank, status_of)
            if starters_out:
                shares = _inherited_shares(depth, depth_team, position, pos_rank,
                                           starters_out, status_of)
                shares = {n: s for n, s in shares.items() if n not in ongoing}
                vacated = opportunity_tools.vacated_volume(
                    opp_index, list(shares), week, share=shares)
                if vacated:
                    inherited_from = {n: _absence_detail(status_of, n, depth_team, week)
                                      for n in shares}
        # A gained role is priced only when no teammate's absence explains it
        # (`role_shift.UP_STRENGTH`, `_role_gain`).
        role_gain = None
        if role and role.get("role_trend") == "role_up" \
                and float(role.get("gain_multiplier") or 1.0) > 1.0:
            explained = (_gain_explained_by_absence(
                depth, depth_team, position, pos_rank, opp_index, name, week,
                role.get("break_week"), played_weeks) if depth and opp_index and week and name
                else None)
            role_gain = _role_gain(role, explained, returning_seen, starters_out)
        # A lost role (role_shift) weights the games since it from that week.
        break_week = (role or {}).get("reweight_from_week")
        # Injury-shortened games (`role_shift.injury_exit_weeks`: a 12%-snap
        # exit, a concussion in the first quarter) are not his rate: left out
        # of the volume like a missed game, unless that leaves too few games.
        skip = frozenset((role or {}).get("injury_exit_weeks") or [])
        deflated_volume: dict[str, dict] = {}
        deflated_base = deflated_games = None
        if opp_index and week and name:
            opp_base = opportunity_tools.opportunity_base_for(
                opp_index, name, position, week, ppr=ppr,
                extra_volume=vacated or None, scoring=model, break_week=break_week,
                exclude_weeks=skip or None,
            )
            if opp_base is None and skip:
                skip = frozenset()
                opp_base = opportunity_tools.opportunity_base_for(
                    opp_index, name, position, week, ppr=ppr,
                    extra_volume=vacated or None, scoring=model, break_week=break_week,
                )
            if opp_base is not None:
                base = round(opp_base, 1)
                base_source = "opportunity"
                if vacated:
                    # His own volume without the absent starter's, so ROS can
                    # price the inherited part only while the starter is out.
                    own = opportunity_tools.opportunity_base_for(
                        opp_index, name, position, week, ppr=ppr, scoring=model,
                        break_week=break_week, exclude_weeks=skip or None)
                    own_base = round(own, 1) if own is not None else None
            if returning and opp_base is not None:
                # His own base from the games he played *with* them: one game
                # will do (it is regressed by its count), none and it is the
                # rank prior.
                exclude = frozenset(w for r in returning for w in r["missed_weeks"]) | skip
                kept = opportunity_tools.opportunity_base_for(
                    opp_index, name, position, week, ppr=ppr, scoring=model,
                    exclude_weeks=exclude, break_week=break_week, min_games=1)
                lookback = QB_LOOKBACK if position == "QB" else DEFAULT_LOOKBACK
                deflated_games = len(opportunity_tools.prior_games(
                    opp_index, name, week, exclude)[-lookback:]) if kept is not None else 0
                deflated_base = round(kept if kept is not None
                                      else base_ppg(position, pos_rank, ppr, model), 1)
                # Never a lift: weeks without the teammate that were not
                # bigger weeks for him are no reason to change his rate.
                if deflated_base >= (own_base if own_base is not None else base):
                    returning, deflated_base, deflated_games = [], None, None
                else:
                    deflated_volume = _volume_change(opp_index, name, week, exclude, break_week,
                                                     skip)

        # 2) Matchup vs opponent defense
        matchup_tier = "unknown"
        if position in VBD_POSITIONS and opponent:
            try:
                m = self.defense.get_matchup_difficulty(position, opponent, rankings)
                matchup_tier = m.get("matchup_tier", "unknown")
            except Exception:
                matchup_tier = "unknown"
        matchup_mult = matchup_multiplier(position, matchup_tier)
        # The continuous factor replaces the tier where the rankings carry the
        # raw averages: it is priced in this league's reception value and
        # counts from week 2, where the tier stays neutral until week 5.
        ratio = None
        if position in VBD_POSITIONS and opponent:
            ratio = matchup_ratio(_ranking_entry(rankings, position, opponent), ppr)
            if ratio is not None:
                matchup_mult = matchup_factor(position, ratio)

        # 3) Game environment (Vegas implied team total)
        implied_total = None
        opponent_implied_total = None
        env_is_fallback = True
        if team:
            try:
                game = self.vegas.get_game_lines(team, lines, opponent=opponent)
                # Compare canonical to canonical. `get_game_lines` normalizes
                # its lookup but returns the canonical spelling, so a caller
                # passing Sleeper's `WAS`/`JAC`/`LA` would fail this test on a
                # HOME game and read the *opponent's* implied total instead.
                canonical = normalize_team(team) or team
                is_home = game.get("home_team") == canonical
                implied_total = game.get("home_implied_total") if is_home else game.get("away_implied_total")
                opponent_implied_total = (
                    game.get("away_implied_total") if is_home else game.get("home_implied_total")
                )
                env_is_fallback = bool(game.get("is_fallback"))
            except Exception as e:
                # Never silent: a payload-shape change here would send every
                # player to the neutral fallback with no trace in the logs.
                logger.warning(f"Vegas lookup failed for {team}: {e}")
        env_mult = _environment_mult(implied_total, env_is_fallback)

        # Defenses and kickers are priced off the game total directly rather
        # than off a positional-rank baseline: neither has a market value to
        # rank against, so both used to return a constant (7.0 / 8.0) for every
        # team in every matchup. A defense keys on the *opponent's* total — the
        # generic path scaled it by its own, which is backwards.
        if position in DEFENSE_POSITIONS:
            usable = None if env_is_fallback else opponent_implied_total
            # The tiers are Sleeper's defaults; the league's own points-allowed
            # tiers, TD and takeaway values rescale them.
            base = round(defense_base(usable) * model.defense_scale(usable), 2)
            base_source = "opponent_total"
            matchup_mult = 1.0
            env_mult = 1.0
        elif position == "K":
            usable = None if env_is_fallback else implied_total
            # Distance tiers, misses and PATs at the league's values. A league
            # that does not score kickers projects them at zero.
            base = round(kicker_base(usable) * model.kicker_scale(), 2)
            base_source = "team_total"
            matchup_mult = 1.0
            env_mult = 1.0

        # 4) Usage & 5) injury. The opportunity base already embeds volume/usage
        #    trend, so skip the usage multiplier there to avoid double-counting.
        usage_mult = (
            1.0 if base_source == "opportunity"
            else _usage_mult(usage.get("snap_percentage"), usage.get("usage_trend"))
        )
        inj_mult = practice_adjusted_mult(injury.get("status"), injury.get("practice_status"),
                                          injury.get("practice_pattern"))
        # The published gameday decision (`_mark_gameday`) settles whether he
        # plays: officially inactive is 0, confirmed active is priced on what
        # a player who suits up scores (`confirmed_active_mult`).
        if injury.get("gameday") == "inactive":
            inj_mult = 0.0
        elif injury.get("gameday") == "active":
            inj_mult = confirmed_active_mult(injury.get("status"), injury.get("practice_status"),
                                             injury.get("practice_pattern"))

        # 6) Weather (opt-in): only applied when the caller supplies wind/roof
        #    (e.g. from get_weather_forecast). The backtest shows the effect is
        #    small and rare — real in windy games, ~noise otherwise — so it is
        #    deliberately not always-on. Neutral (1.0) when no weather given.
        weather = player.get("weather") or {}
        weather_mult = weather_multiplier(
            position, weather.get("wind_mph") or 0.0, weather.get("precip_in") or 0.0,
            weather.get("temp_f"), bool(weather.get("is_dome")),
        ) if weather else 1.0

        sample = None
        if base_source == "opportunity" and opp_index and week and name:
            sample = opportunity_tools.usage_sample(opp_index, name, week,
                                                    exclude_weeks=skip or None)

        # Two or three games of opportunity are a small sample: the rate is
        # regressed toward the rank bucket exactly as ROS prices later weeks
        # (`ros.regressed_rate`, PRIOR_GAMES games-equivalent of prior), so
        # the weekly and ROS numbers share one per-game rate. Volume inherited
        # from an absent starter is added back on top, unregressed. Weekly
        # backtest (2023-25): model MAE weeks 3-4 5.72 -> 5.54, weeks 5+
        # 5.64 -> 5.55.
        rate = base
        prior_ppg = prior_weight = None
        if base_source == "opportunity":
            games = int((sample or {}).get("games") or 0)
            prior_ppg = base_ppg(position, pos_rank, ppr, model)
            own = own_base if own_base is not None else base
            prior_weight = round(PRIOR_GAMES / (games + PRIOR_GAMES), 2)
            rate = round(regressed_rate(own, prior_ppg, games) + (base - own), 2)
            if deflated_base is not None and all(
                    r["games_until_return"] == 0 for r in returning):
                # The teammate is back: the rate from their games together
                # takes `1 - RETURNING_KEEP_WEIGHT` of it (ROS does the same
                # from a later return, `ros._returning`).
                kept_rate = regressed_rate(deflated_base, prior_ppg, deflated_games or 0)
                rate = round(RETURNING_KEEP_WEIGHT * rate
                             + (1 - RETURNING_KEEP_WEIGHT) * (kept_rate + (base - own)), 2)

        projected = round(rate * matchup_mult * env_mult * usage_mult * weather_mult * inj_mult, 1)
        vol = _VOLATILITY.get(position, 0.35)
        if inj_mult == 0.0:
            floor = ceiling = 0.0
        else:
            floor = round(projected * (1 - vol), 1)
            ceiling = round(projected * (1 + vol), 1)
        has_real_usage = (
            usage.get("snap_percentage") is not None
            or usage.get("usage_trend") is not None
        )
        conf = projection_confidence(
            has_market=bool(market),
            base_source=base_source,
            usage_games=(sample or {}).get("games", 0),
            volume_cv=(sample or {}).get("volume_cv"),
            has_real_usage=has_real_usage,
            vegas_real=not env_is_fallback,
            injury_mult=inj_mult,
            inherits_volume=bool(vacated),
        )
        role = role or {}
        conf = max(0, min(100, conf + int(role.get("confidence_delta") or 0)))
        conf_level = "high" if conf >= 80 else "medium" if conf >= 60 else "low"

        return {
            "player": name,
            "position": position,
            "team": team,
            "opponent": opponent,
            "projected_points": projected,
            "floor": floor,
            "ceiling": ceiling,
            "confidence": conf,
            "confidence_level": conf_level,
            "matchup_tier": matchup_tier,
            "implied_total": implied_total,
            "opponent_implied_total": opponent_implied_total,
            "vegas_active": not env_is_fallback,
            "breakdown": {
                "base_ppg": base,
                "base_source": base_source,
                "position_rank": pos_rank,
                # Opportunity base only: the rank-bucket prior it is regressed
                # toward, the prior's weight, and the rate actually priced.
                **({"prior_ppg": prior_ppg, "prior_weight": prior_weight,
                    "regressed_base_ppg": rate} if prior_ppg is not None else {}),
                "matchup_mult": round(matchup_mult, 3),
                # Opponent's points allowed to the position vs an average
                # defense, shrunk (None: the tier alone priced the matchup).
                "matchup_ratio": round(ratio, 3) if ratio is not None else None,
                "environment_mult": round(env_mult, 3),
                "usage_mult": round(usage_mult, 3),
                "weather_mult": round(weather_mult, 3),
                "injury_mult": round(inj_mult, 3),
                # What the confidence rests on: weeks of real usage behind the
                # opportunity base, and how much that weekly volume swings.
                "usage_games": (sample or {}).get("games"),
                "volume_cv": (sample or {}).get("volume_cv"),
                # Which unavailable teammates were priced in, and the volume
                # inherited from them. Empty when nobody ahead is out, or when
                # they have no recent volume to vacate.
                "starters_out_ahead": starters_out,
                "vacated_volume": vacated,
                # Only when volume was inherited: the opportunity base without
                # it, and whoever it came from -- status, report text, return
                # date, reserve placement -- which ROS prices the absence on.
                **({"own_base_ppg": own_base, "inherited_from": inherited_from}
                   if own_base is not None else {}),
                # Higher-valued teammates back (or due back) from an absence
                # that inflated his trailing volume, and that volume with and
                # without the weeks they missed. `deflated_base_ppg` is his
                # base over the `deflated_games` games with them; from the
                # teammate's return (this week: `regressed_base_ppg`; later:
                # ROS) it keeps `RETURNING_KEEP_WEIGHT` of the rate.
                "returning_teammates": returning,
                "deflated_volume": deflated_volume,
                **({"deflated_base_ppg": deflated_base, "deflated_games": deflated_games}
                   if deflated_base is not None else {}),
                # The first week of a lost role, weighted up in the volume
                # (`opportunity.POST_BREAK_WEIGHT`); None without one.
                "role_reweight_from_week": break_week,
                # Injury-shortened games left out of the volume like a miss.
                "injury_exit_weeks": sorted(skip),
                # His team's latest game: active with (near) no offensive
                # snaps (`active_without_snaps`); priced by `_apply_snap_risk`.
                **({"active_no_snaps": role["active_no_snaps"]}
                   if (role or {}).get("active_no_snaps") else {}),
            },
            # A recent change of role (`role_shift`): the read, the multiplier
            # on Sleeper's share of the blend, and what moved.
            "role_trend": role.get("role_trend", "insufficient_data"),
            "role_multiplier": float(role.get("role_multiplier", 1.0)),
            "role_flags": list(role.get("role_flags") or []),
            # A gained role's candidate multiplier, and whether it was priced
            # or explained by a teammate's absence (None: no gain to price).
            # This week's Sleeper share only (the backtest measured the next
            # game): ROS's later weeks read `role_multiplier`, a lost role.
            "role_gain": role_gain,
            "value_source": (
                "opportunity" if base_source == "opportunity"
                else "fantasycalc" if market else "baseline"
            ),
            "injury_status": injury.get("status"),
            "injury_source": injury.get("source"),
            # The reported practice line priced into injury_mult, if any.
            "practice_status": injury.get("practice_status"),
            "practice_pattern": injury.get("practice_pattern"),
            "practice_source": injury.get("practice_source"),
            # The published gameday decision, once there is one: "active" /
            # "inactive" (`gameday_inactives`); None before the window.
            **({"gameday_status": injury["gameday"],
                "gameday_note": injury.get("gameday_note"),
                "gameday_source": injury.get("gameday_source"),
                "reported_injury_status": injury.get("reported_status", injury.get("status"))}
               if injury.get("gameday") else {}),
            "on_bye": False,
            # "unknown" when there was neither an opponent nor a cached
            # schedule to check against: projected as playing, but unverified.
            "bye_status": bye["status"],
            "bye_reason": bye["reason"],
        }

    def _status_lookup(self, season: int | None = None, week: int | None = None):
        """``(name, team) -> injury status`` from the ESPN/CBS report table.

        Returns a function so a missing database degrades to "everyone
        available" rather than to an exception. Uses the report table rather
        than Sleeper's player list because a teammate's availability has to be
        known for players who are not on the roster being projected.
        """
        index: dict[tuple[str, str], str] = {}
        reports: dict[tuple[str, str], dict] = {}
        rows: list[dict] = []
        # `getattr`, not `self.db`: the engine is legitimately built via
        # `__new__` with only the dependencies a caller needs stubbed, and a
        # missing handle must degrade to "everyone available" rather than raise
        # from inside a projection.
        db = getattr(self, "db", None)
        if db is not None:
            try:
                from . import status_carryover
                from .opportunity_tools import norm_name
                rows = status_carryover.current_reports(db, season=season, week=week)
                for row in rows:
                    name = norm_name(row.get("player_name"))
                    team = normalize_team(row.get("team_id")) or ""
                    status = row.get("injury_status")
                    if name and status:
                        index[(name, team)] = status
                        reports[(name, team)] = row
            except Exception as e:
                logger.debug(f"injury lookup unavailable for depth pricing: {e}")

        def _get(name: str, team: str) -> str | None:
            from .opportunity_tools import norm_name
            return index.get((norm_name(name), team))

        def _detail(name: str, team: str) -> dict:
            from .opportunity_tools import norm_name
            return _report_absence(reports.get((norm_name(name), team)), db)

        def _practice(name: str, team: str) -> str | None:
            """A teammate's latest reported practice day this week."""
            if db is None:
                return None
            from .practice_reports import lookup_practice
            return (lookup_practice(db, name, team) or {}).get("latest")

        def _practice_week(name: str, team: str) -> dict | None:
            """A player's practice line this week (`practice_reports.summarize`),
            stored days plus the day his current report blurb names."""
            from .opportunity_tools import norm_name
            from .practice_reports import lookup_practice_with_note
            row = reports.get((norm_name(name), team)) or {}
            try:
                return lookup_practice_with_note(db, name, team, row.get("injury_description"),
                                                 row.get("date_reported"))
            except Exception as e:  # context only
                logger.debug(f"practice week unavailable for {name}: {e}")
                return None

        # Function attributes ride along on the lookup; `Any` because a plain
        # function type has no such attributes for the checker.
        lookup: Any = _get
        lookup.detail = _detail
        lookup.practice = _practice
        lookup.practice_week = _practice_week
        # The report text's role / availability signals, every player's
        # (`news_signals`): the injury blurbs and the stored news items of
        # every source (`news_sources`); empty without a database.
        try:
            lookup.news = news_signals.index_for(db, rows)
        except Exception as e:  # never sink a projection on a blurb
            logger.debug(f"news signals unavailable: {e}")
            lookup.news = {}
        lookup.week = news_signals.current_week(db) if db is not None else None
        return lookup

    def _qb_depth_order(self) -> dict[str, list[str]]:
        """``{team: [QB names by Sleeper depth_chart_order]}`` from the athlete
        cache: names a backup quarterback the market does not value
        (`qb_coupling.receiver_context`). Empty without a database."""
        import json
        db = getattr(self, "db", None)
        if db is None or not hasattr(db, "get_athletes_by_positions"):
            return {}
        rooms: dict[str, list[tuple[int, str]]] = {}
        try:
            for row in db.get_athletes_by_positions(["QB"]) or []:
                raw = row.get("raw")
                raw = json.loads(raw) if isinstance(raw, str) else (raw or {})
                order, team = raw.get("depth_chart_order"), normalize_team(row.get("team_id"))
                if team and row.get("full_name") and isinstance(order, int) and order > 0:
                    rooms.setdefault(team, []).append((order, row["full_name"]))
        except Exception as e:  # context only; never sink a projection
            logger.debug(f"QB depth chart unavailable: {e}")
            return {}
        return {team: [n for _, n in sorted(qbs)] for team, qbs in rooms.items()}

    async def project_many(
        self, players: list[dict], scoring: str = "ppr", superflex: bool = False,
        num_teams: int = 12, season: int | None = None, week: int | None = None,
        db=None,
    ) -> dict:
        # `scoring` may be a label, a number, a Sleeper scoring_settings dict or
        # a LeagueScoring carrying the league's full settings.
        model = resolve_scoring(scoring)
        ppr = model.rec
        # The cached schedule decides byes. None when the week is not cached,
        # in which case nobody is assumed to be on bye.
        schedule = week_schedule(db if db is not None else getattr(self, "db", None),
                                 season, week)
        # Values, defense rankings, Vegas lines and the opportunity game logs
        # are independent (mostly network) reads: fetched together. Opportunity
        # baseline needs season + week (>1); otherwise the rank-bucket baseline
        # is used (backward compatible).
        async def _read(fetch, *args) -> Any:
            # Resolved inside the coroutine so a failure of any kind (even a
            # non-awaitable stub) lands in its own slot, as it did sequentially.
            return await fetch(*args)

        async def _no_logs() -> dict:
            return {}

        use_logs = bool(season and week and week > 1)
        values_index: Any
        rankings: Any
        lines: Any
        logs: Any
        values_index, rankings, lines, logs = await asyncio.gather(
            _read(lambda: self.values.get_values(ppr, 2 if superflex else 1, num_teams, False)),
            _read(lambda: self.defense.fetch_defense_rankings()),
            _read(lambda: self.vegas.fetch_current_lines()),
            _read(opportunity_tools._fetch_game_logs, season) if use_logs else _no_logs(),
            return_exceptions=True,
        )
        if isinstance(values_index, BaseException):
            raise values_index
        rankings = {} if isinstance(rankings, BaseException) else rankings
        lines = {} if isinstance(lines, BaseException) else lines
        opp_index: dict = {}
        if use_logs and not isinstance(logs, BaseException):
            try:
                opp_index = opportunity_tools.build_name_index(logs)
            except Exception:
                opp_index = {}

        # Depth + availability, so a backup whose starter is out inherits some
        # of the vacated volume instead of being priced as a backup.
        depth = _depth_map(values_index)
        status_of = self._status_lookup(season, week)
        # From the inactives window until the game ends, the published
        # decisions override the week's designations for the players
        # projected and for their teammates (the starting QB a receiver's
        # coupling reads). Nothing is fetched outside a window.
        gameday = await _safe_gameday(db if db is not None else getattr(self, "db", None),
                                      season, week)
        if gameday:
            status_of = _with_gameday(status_of, gameday)
            players = [_mark_gameday(p, gameday) for p in players]
        # Recent role changes, from the same game logs plus Sleeper's weekly
        # snap counts (cached per week).
        roles, played_weeks = await _role_reads(players, logs if opp_index else {},
                                                opp_index, season, week,
                                                db=db if db is not None
                                                else getattr(self, "db", None))

        projections = [
            self._project_one(p, values_index, rankings, lines, opp_index, week, ppr,
                              depth, status_of, schedule, scoring_model=model,
                              role=role, played_weeks=played_weeks)
            for p, role in zip(players, roles, strict=True)
        ]
        # Sleeper's week before the context: it tiers a backup quarterback the
        # market does not rank (`qb_coupling.backup_rank`), and the blend
        # reads the same index.
        sleeper_index = await _safe_sleeper_index(season, week)
        _attach_context(projections, depth, status_of, opp_index, week,
                        qb_order=self._qb_depth_order(),
                        sleeper_ranks=qb_coupling.sleeper_qb_ranks(sleeper_index))
        await _apply_unit_fallback(projections, season, model)
        blend_summary = await _apply_sleeper_blend(projections, players, season, week, model,
                                                   index=sleeper_index)
        _apply_snap_risk(projections)
        return {
            "projections": projections,
            "projection_sources": blend_summary["sources"],
            "sleeper_projections_active": blend_summary["active"],
            **({"warnings": blend_summary["warnings"]} if blend_summary["warnings"] else {}),
            "values_source": values_index.get("source"),
            "vegas_active": bool(lines),
            "opportunity_active": bool(opp_index),
            "schedule_known": schedule is not None,
            "on_bye": [p["player"] for p in projections if p.get("on_bye")],
            # Stated rather than assumed: the same roster is worth visibly
            # different points in full vs half PPR, and the FLEX order changes.
            "scoring": scoring if isinstance(scoring, str) else model.label,
            "ppr": ppr,
            "scoring_used": model.summary(),
        }


async def _safe_gameday(db, season: int | None, week: int | None) -> dict:
    """`gameday_inactives.gameday_statuses` (a seam for tests). Never raises."""
    try:
        from .gameday_inactives import gameday_statuses
        return await gameday_statuses(db, season, week)
    except Exception as e:  # context only; never sink a projection
        logger.debug(f"gameday statuses unavailable: {e}")
        return {}


def _gameday_hit(gameday: dict, name: str | None, team: str | None) -> dict | None:
    from .opportunity_tools import norm_name
    if not gameday or not name:
        return None
    return gameday.get((norm_name(name), normalize_team(team) or (team or "").upper()))


def _mark_gameday(player: dict, gameday: dict) -> dict:
    """The player with his published gameday decision on ``injury``:
    ``gameday`` "active" / "inactive" (+ note, source). Inactive also becomes
    his status (the reported one kept as ``reported_status``), so every
    consumer of the projection reads him as out."""
    hit = _gameday_hit(gameday, player.get("name") or player.get("player_name"),
                       player.get("team"))
    if not hit:
        return player
    injury = dict(player.get("injury") or {})
    injury.update({"gameday": hit["status"], "gameday_note": hit.get("note"),
                   "gameday_source": hit.get("source")})
    if hit["status"] == "inactive":
        injury["reported_status"] = injury.get("status")
        injury["status"] = "Inactive"
    return {**player, "injury": injury}


def _with_gameday(status_of, gameday: dict):
    """``status_of`` with the published decisions first: "Inactive" for an
    officially inactive player, "Active" for a confirmed active one (he plays:
    no depth inheritance, no coupling cut). ``.gameday(name, team)`` gives
    the raw decision; the other attributes carry over."""
    def _get(name: str, team: str) -> str | None:
        hit = _gameday_hit(gameday, name, team)
        if hit:
            return "Inactive" if hit["status"] == "inactive" else "Active"
        return status_of(name, team)

    def _decision(name: str, team: str) -> str | None:
        return (_gameday_hit(gameday, name, team) or {}).get("status")

    lookup: Any = _get  # carries function attributes (see `_status_lookup`)
    for attr in ("detail", "practice", "practice_week", "news", "week"):
        if hasattr(status_of, attr):
            setattr(lookup, attr, getattr(status_of, attr))
    lookup.gameday = _decision
    return lookup


async def _role_reads(players: list[dict], logs: dict, opp_index: dict,
                      season: int | None, week: int | None, db=None):
    """``([role_shift.classify per player], played_weeks)``.

    The usage rows are `usage_trends`'s, built from the game logs already
    loaded and Sleeper's weekly stat lines for the last
    `role_shift.LOOKBACK_WEEKS` weeks (snap share, red zone); without them
    the read runs on nflverse shares alone. `played_weeks(sleeper_id)` is the
    set of those weeks a player took an offensive snap, which tells a
    teammate's absence from a quiet game. Never raises.
    """
    neutral = [None] * len(players)

    def _no_snaps(_pid):
        return set()

    if not logs or not opp_index or not season or not week or week < 2:
        return neutral, _no_snaps
    weeks = list(range(max(1, week - role_shift.LOOKBACK_WEEKS), week))
    try:
        fetched = await asyncio.gather(
            *(usage_trends._fetch_week_stats(season, w) for w in weeks), return_exceptions=True)
    except Exception:
        fetched = []
    week_stats = {w: s for w, s in zip(weeks, fetched, strict=False) if isinstance(s, dict)}
    try:
        team_carries = usage_trends.team_week_carries(logs)
        played_teams = usage_trends.teams_with_games(logs)
    except Exception as e:
        logger.debug(f"role-shift inputs unavailable: {e}")
        return neutral, _no_snaps
    reads: list[dict | None] = []
    for p in players:
        position = (p.get("position") or "").upper()
        name = p.get("name") or p.get("player_name")
        entry = opp_index.get(opportunity_tools.norm_name(name)) if name else None
        if position not in role_shift.ROLE_METRICS or entry is None:
            reads.append(None)
            continue
        team = normalize_team(p.get("team")) or entry.get("team") or ""
        rows = role_shift.player_rows(entry, team, weeks, team_carries, played_teams,
                                      week_stats, p.get("player_id"), db=db)
        read = role_shift.classify(rows, position)
        # Injury-shortened games, whatever the read (an insufficient or
        # stable one carries none): the volume base leaves them out.
        read["injury_exit_weeks"] = sorted(r["week"] for r in rows if r.get("injury_exit"))
        idle = active_without_snaps(week_stats, p.get("player_id"))
        if idle:
            read["active_no_snaps"] = idle
        reads.append(read)

    def _played(pid) -> set[int]:
        pid = str(pid or "")
        return {w for w, s in week_stats.items()
                if pid and float((s.get(pid) or {}).get("off_snp") or 0) > 0}

    return reads, _played


# Snap risk: a player whose snaps are in doubt, not his availability --
# "limited snaps" / "pitch count" news (`news_signals`), or a last game he
# was active for and barely played (Ladd McConkey, week 5 2026: active, 0
# snaps, foot; week 6 no designation, LP-LP-FP, "even with a pitch count").
# Sleeper's stat line and our trailing volume both read him as a full-time
# receiver, so the ±1σ band (`_VOLATILITY`, calibrated on all player-weeks)
# is too narrow below: a capped or aborted day scores near zero. Heuristic,
# not backtested -- the blurb history has no flagged sample to fit yet (see
# `news_signals.EFFECTS`) -- and kept conservative: the calibrated widths
# stay for everyone else; the floor is widened by SNAP_RISK_FLOOR_WIDEN (a
# WR's band below the mean 0.68 -> 0.88 of it) and the mean cut by
# SNAP_RISK_MEAN_MULT only after the zero-snap game, which neither Sleeper's
# line nor our volume prices (news alone already moves our share through
# `news_signals`' limited_snaps multiplier, so it lowers the floor only).
SNAP_RISK_SHARE = 10.0           # % of his team's offensive snaps: "near zero"
SNAP_RISK_PRIOR_SHARE = 30.0     # ... after an earlier week with a real role
SNAP_RISK_FLOOR_WIDEN = 1.3
SNAP_RISK_MEAN_MULT = 0.93
SNAP_RISK_CONFIDENCE = -5
SNAP_RISK_NEWS_WEIGHT = 0.5      # a limited_snaps flag at least this recent/strong


def active_without_snaps(week_stats: dict[int, dict], player_id) -> dict | None:
    """``{week, snap_share}`` when his team's latest game in ``week_stats``
    (Sleeper weekly lines) had him active (``gms_active``) with under
    `SNAP_RISK_SHARE` % of the offensive snaps; None otherwise (or unknown).

    A backup who never plays offense is no snap question: an earlier week
    must show a real role (`SNAP_RISK_PRIOR_SHARE`)."""
    pid = str(player_id or "")
    if not pid or not week_stats:
        return None
    shares: list[tuple[int, float]] = []  # (week, share) of his active team-weeks, latest first
    for wk in sorted(week_stats, reverse=True):
        line = (week_stats.get(wk) or {}).get(pid)
        if not isinstance(line, dict) or not float(line.get("tm_off_snp") or 0):
            continue  # no line (bye, or not listed): look further back
        if not float(line.get("gms_active") or 0):
            if not shares:
                return None  # inactive last time: an absence, not a snap question
            continue
        shares.append((wk, 100.0 * float(line.get("off_snp") or 0) / float(line["tm_off_snp"])))
    if not shares or shares[0][1] >= SNAP_RISK_SHARE:
        return None
    if not any(share >= SNAP_RISK_PRIOR_SHARE for _, share in shares[1:]):
        return None
    return {"week": shares[0][0], "snap_share": round(shares[0][1], 1)}


def snap_risk(proj: dict) -> dict | None:
    """Why his snaps are in doubt this week (see `SNAP_RISK_SHARE`), or None."""
    reasons = []
    idle = (proj.get("breakdown") or {}).get("active_no_snaps")
    if idle:
        reasons.append(f"active in week {idle['week']} with {idle['snap_share']:.0f}% of the snaps")
    for f in proj.get("news_flags") or []:
        name = f.get("flag") if isinstance(f, dict) else f
        weight = float((f.get("weight") if isinstance(f, dict) else 1.0) or 0.0)
        if name == "limited_snaps" and weight >= SNAP_RISK_NEWS_WEIGHT:
            reasons.append("news: limited snaps / pitch count")
            break
    if not reasons:
        return None
    return {"reasons": reasons, "mean_mult": SNAP_RISK_MEAN_MULT if idle else 1.0,
            "floor_widen": SNAP_RISK_FLOOR_WIDEN}


def _apply_snap_risk(projections: list[dict]) -> None:
    """Lower the floor (and, after a zero-snap game, the mean) of players
    whose snaps are in doubt, in place (``snap_risk`` on the row). Never
    raises."""
    for proj in projections:
        try:
            if proj.get("on_bye") or not proj.get("projected_points") \
                    or proj.get("gameday_status") == "inactive":
                continue
            risk = snap_risk(proj)
            if not risk:
                continue
            vol = _VOLATILITY.get((proj.get("position") or "").upper(), 0.35)
            mean = round(float(proj["projected_points"]) * risk["mean_mult"], 1)
            proj["projected_points"] = mean
            proj["floor"] = round(mean * max(0.0, 1 - vol * risk["floor_widen"]), 1)
            proj["ceiling"] = round(mean * (1 + vol), 1)
            proj["snap_risk"] = risk
            conf = max(0, min(100, int(proj.get("confidence") or 0) + SNAP_RISK_CONFIDENCE))
            proj["confidence"] = conf
            proj["confidence_level"] = "high" if conf >= 80 else "medium" if conf >= 60 else "low"
        except Exception as e:  # additive: never sink the projection
            logger.debug(f"snap risk failed for {proj.get('player')}: {e}")


def _attach_context(projections: list[dict], depth: dict, status_of, opp_index: dict,
                    week: int | None, qb_order: dict | None = None,
                    sleeper_ranks: dict | None = None) -> None:
    """Quarterback coupling and news flags on each projection, in place.

    Sets ``qb_context`` (a WR/TE whose starting QB is Out/Doubtful, or
    Questionable without practising,
    `qb_coupling.receiver_context`), ``teammate_context`` (a QB whose top
    pass catchers are out, `qb_coupling.catchers_context`), ``news_flags``
    and ``news_adjustment`` (`news_signals`), the multipliers the blend
    applies (``breakdown.qb_model_mult`` / ``qb_sleeper_mult`` /
    ``news_model_mult``) and the confidence they move. Never raises.
    """
    news_index = getattr(status_of, "news", None) if status_of is not None else None
    for proj in projections:
        proj.setdefault("news_flags", [])
        if proj.get("on_bye"):
            continue
        try:
            _context_one(proj, depth, status_of, opp_index, week, news_index,
                         qb_order, sleeper_ranks)
        except Exception as e:  # context is additive; never sink the projection
            logger.debug(f"projection context failed for {proj.get('player')}: {e}")


def _context_one(proj: dict, depth: dict, status_of, opp_index: dict, week: int | None,
                 news_index: dict | None, qb_order: dict | None = None,
                 sleeper_ranks: dict | None = None) -> None:
    name, position = proj.get("player") or "", (proj.get("position") or "").upper()
    team = normalize_team(proj.get("team")) or (proj.get("team") or "").upper()
    bd = proj.setdefault("breakdown", {})
    conf_delta = 0
    if position in qb_coupling.RECEIVER_MULT:
        ctx = qb_coupling.receiver_context(depth, team, position, name, status_of,
                                           opp_index, week, qb_order=qb_order,
                                           sleeper_ranks=sleeper_ranks)
        if ctx:
            # ROS carries the model multiplier through the starter's absence.
            from .ros import _starter_absence
            detail = _absence_detail(status_of, ctx["starter"], team, week)
            ctx["games_out"] = _starter_absence(detail, season_week=week)
            if not ctx["games_out"] and ctx.get("applied"):
                # Questionable / Doubtful, but the report expects more than
                # this week ("could miss multiple games", "week-to-week"):
                # ROS keeps the cut for that long.
                games, phrase = qb_coupling.multi_game_absence(
                    detail, news_signals.signals_for(news_index, ctx["starter"], team))
                if games:
                    ctx["games_out"] = games
                    ctx["reason"] += f"; {phrase} per the report — cut kept {games} games in ROS"
            proj["qb_context"] = ctx
            bd["qb_model_mult"] = ctx["model_mult"]
            bd["qb_sleeper_mult"] = ctx["sleeper_mult"]
    elif position == "QB":
        ctx = qb_coupling.catchers_context(depth, team, status_of)
        if ctx:
            proj["teammate_context"] = ctx
            conf_delta += int(ctx.get("confidence_delta") or 0)
    flags = news_signals.signals_for(news_index, name, team)
    current = getattr(status_of, "week", None)
    if week and current and week > current:
        # "Ruled out", "limited on Wednesday": about this week's game, and the
        # projection is for a later one.
        flags = [f for f in flags if f.get("flag") not in news_signals.GAME_FLAGS]
    proj["news_flags"] = flags
    if proj.get("gameday_status") == "active":
        # Confirmed active: the week's "unlikely to play" is settled.
        flags = [f for f in flags if f.get("flag") not in news_signals.AVAILABILITY_FLAGS]
    if flags:
        adj = news_signals.adjustment(flags, proj.get("role_trend"),
                                      availability(proj.get("injury_status")))
        proj["news_adjustment"] = adj
        bd["news_model_mult"] = adj["model_mult"]
        conf_delta += adj["confidence_delta"]
    if conf_delta and not proj.get("on_bye"):
        conf = max(0, min(100, int(proj.get("confidence") or 0) + conf_delta))
        proj["confidence"] = conf
        proj["confidence_level"] = "high" if conf >= 80 else "medium" if conf >= 60 else "low"


async def _unit_matchup(position: str, team: str, opponent: str, season: int, model):
    """The K/DEF offense read start/sit uses (a seam for tests)."""
    from .streaming_tools import unit_matchup
    return await unit_matchup(position, team, opponent, season, model)


_UNIT_FIELDS = ("offense_rank", "offense_side", "points_per_game", "games",
                "matchup_tier", "tier_withheld", "source_season", "is_fallback")


async def _apply_unit_fallback(projections: list[dict], season: int | None, model) -> None:
    """Price K/DEF off the season's scoring when there are no Vegas totals.

    Without a game total `defense_base` / `kicker_base` return one constant for
    all 32 teams, so every kicker and defense projected the same. Start/sit
    already fell back to the offense read (the opponent's scoring for a
    defense, his own team's for a kicker); this is the same fallback in the
    engine, so project_player(s), waivers and ROS see it too. In place; a
    failed lookup leaves the constant.
    """
    if not season:
        return
    for proj in projections:
        position = (proj.get("position") or "").upper()
        if position not in DEFENSE_POSITIONS and position != "K":
            continue
        if proj.get("vegas_active") or proj.get("on_bye") or not proj.get("opponent"):
            continue
        try:
            unit = await _unit_matchup(position, proj.get("team") or "", proj["opponent"],
                                       season, model)
        except Exception as e:
            logger.debug(f"K/DEF offense read failed for {proj.get('player')}: {e}")
            continue
        if not unit or unit.get("projected_points") is None:
            continue
        bd = proj.setdefault("breakdown", {})
        mult = float(bd.get("injury_mult", 1.0)) * float(bd.get("weather_mult", 1.0))
        projected = round(float(unit["projected_points"]) * mult, 1)
        vol = _VOLATILITY.get(position, 0.35)
        proj["projected_points"] = projected
        proj["floor"] = 0.0 if mult == 0 else round(projected * (1 - vol), 1)
        proj["ceiling"] = 0.0 if mult == 0 else round(projected * (1 + vol), 1)
        proj["matchup_tier"] = unit.get("matchup_tier", proj.get("matchup_tier"))
        proj["unit_matchup"] = {k: unit.get(k) for k in _UNIT_FIELDS}
        bd["base_ppg"] = float(unit["projected_points"])
        bd["base_source"] = "offense_rank"


async def _sleeper_index(season: int, week: int) -> dict:
    """Sleeper's week (a seam for tests)."""
    from .sleeper_projections import fetch_week_projections
    return await fetch_week_projections(season, week)


async def _safe_sleeper_index(season: int | None, week: int | None) -> dict:
    """Sleeper's week, or an empty index when unavailable (never raises)."""
    if not (season and week):
        return {}
    try:
        return await _sleeper_index(season, week) or {}
    except Exception as e:  # the model alone must still answer
        logger.warning(f"Sleeper projections unavailable for {season} wk{week}: {e}")
        return {}


async def _apply_sleeper_blend(projections: list[dict], inputs: list[dict],
                               season: int | None, week: int | None, model,
                               index: dict | None = None) -> dict:
    """Make each projection Sleeper-first, in place (see module doc).

    ``projected_points`` becomes the blend of ours (kept as
    ``model_projection``) and Sleeper's (``sleeper_projection``), floor and
    ceiling are re-centred on it, and ``projection_source`` / ``blend_weights``
    say which it was. Every tool that projects a week goes through
    ``project_many``, so start/sit, the lineup, briefing, waivers, trades and
    ROS's current week all read this one number. Never raises.
    """
    from . import sleeper_projections as sp

    if index is None:
        index = await _safe_sleeper_index(season, week)
    active = bool((index or {}).get("by_id"))
    sources = {"sleeper_blend": 0, "model_only": 0, "bye": 0}
    missing: list[str] = []
    for proj, given in zip(projections, inputs, strict=False):
        bd = proj.setdefault("breakdown", {})
        # Our share's quarterback coupling and news multipliers (see
        # `_attach_context`); the model number reported is the one blended.
        model_mult = (float(bd.get("qb_model_mult", 1.0) or 1.0)
                      * float(bd.get("news_model_mult", 1.0) or 1.0))
        ours = round(float(proj.get("projected_points") or 0.0) * model_mult, 1)
        proj["model_projection"] = ours
        if proj.get("on_bye"):
            proj.update({"sleeper_projection": 0.0, "projection_source": "bye",
                         "blend_weights": dict(sp.MODEL_ONLY_WEIGHTS)})
            sources["bye"] += 1
            continue
        theirs, status = (None, "unavailable")
        if active:
            theirs, status = sp.points_for(
                index, model, player_id=(given or {}).get("player_id"),
                name=proj.get("player"), team=proj.get("team"), position=proj.get("position"))
        bd = proj.setdefault("breakdown", {})
        bd["sleeper_status"] = status
        if theirs is None:
            if model_mult != 1.0:
                vol = _VOLATILITY.get((proj.get("position") or "").upper(), 0.35)
                proj.update({"projected_points": ours,
                             "floor": 0.0 if ours == 0 else round(ours * (1 - vol), 1),
                             "ceiling": 0.0 if ours == 0 else round(ours * (1 + vol), 1)})
            proj.update({"sleeper_projection": None, "projection_source": "model_only",
                         "blend_weights": dict(sp.MODEL_ONLY_WEIGHTS)})
            sources["model_only"] += 1
            missing.append(proj.get("player") or "?")
            continue
        inj = float(bd.get("injury_mult", 1.0))
        # Sleeper's share carries the lost role and the practice week its
        # stat line has not caught up with; ours already prices both (the
        # change-point weights, injury_mult), so it is left alone.
        role_mult = float(proj.get("role_multiplier", 1.0) or 1.0)
        gain = proj.get("role_gain") or {}
        if gain.get("priced"):
            # A back's gained role no absence explains (`role_shift.UP_STRENGTH`).
            role_mult *= float(gain.get("multiplier") or 1.0)
        practice_mult = practice_blend_mult(proj.get("injury_status"),
                                            proj.get("practice_status"),
                                            proj.get("practice_pattern"))
        # A backup quarterback throwing to him: Sleeper's line does not move
        # for it (`qb_coupling`), so its share takes the full multiplier.
        qb_mult = float(bd.get("qb_sleeper_mult", 1.0) or 1.0)
        kind = availability(proj.get("injury_status"))
        sleeper_zeroed = False
        if proj.get("gameday_status") == "active":
            # Confirmed active: Sleeper's share drops its own questionable
            # shading for the played-only share, and no doubtful / out cap
            # applies -- he is playing.
            practice_mult = confirmed_active_blend_mult(proj.get("injury_status"),
                                                        proj.get("practice_status"),
                                                        proj.get("practice_pattern"))
            kind = "healthy" if kind == "healthy" else "questionable"
            # Sleeper zeroed him before the decision (it does for most
            # doubtful players): ours alone.
            sleeper_zeroed = status == "not_projected" or not theirs
        bd["role_mult"] = round(role_mult, 3)
        bd["practice_blend_mult"] = round(practice_mult, 3)
        if sleeper_zeroed:
            blended = round(max(0.0, ours), 1)
            bd["sleeper_zero_overridden"] = True
        else:
            blended = sp.blend(ours, theirs * role_mult * practice_mult * qb_mult,
                               kind, inj, status)
            # The position x tier correction fitted on graded weeks
            # (`calibration`), by his rank in Sleeper's week.
            if blended > 0 and status == "projected":
                rank = calibration.rank_of(
                    index or {}, model, player_id=(given or {}).get("player_id"),
                    name=proj.get("player"), team=proj.get("team"),
                    position=proj.get("position"))
                blended, cal_mult, cal_tier = calibration.calibrate(
                    blended, proj.get("position"), rank)
                if cal_tier:
                    bd["sleeper_rank"] = rank
                    bd["calibration_tier"] = cal_tier
                    bd["calibration_mult"] = round(cal_mult, 3)
            if (proj.get("position") or "").upper() in DEFENSE_POSITIONS and \
                    calibration.CALIBRATION.get("def_components"):
                # Sleeper's line was priced with its scoring events calibrated.
                bd["def_components"] = True
        vol = _VOLATILITY.get((proj.get("position") or "").upper(), 0.35)
        proj.update({
            "projected_points": blended,
            "floor": 0.0 if blended == 0 else round(blended * (1 - vol), 1),
            "ceiling": 0.0 if blended == 0 else round(blended * (1 + vol), 1),
            "sleeper_projection": theirs,
            "projection_source": "model_only" if sleeper_zeroed else "sleeper_blend",
            "blend_weights": (dict(sp.MODEL_ONLY_WEIGHTS) if sleeper_zeroed
                              else sp.weights_for(status)),
        })
        sources["model_only" if sleeper_zeroed else "sleeper_blend"] += 1
    warnings = []
    if missing:
        why = ("Sleeper projections unavailable" if not active
               else "no Sleeper projection for " + ", ".join(missing[:10])
               + (f" (+{len(missing) - 10} more)" if len(missing) > 10 else ""))
        warnings.append(f"{why} — model only (opportunity regressed toward the rank "
                        "prior), less accurate than the Sleeper-first blend.")
        for proj in projections:
            if proj.get("projection_source") == "model_only":
                proj["warning"] = ("No Sleeper projection — our model alone "
                                   "(projection_source: model_only).")
    return {"active": active, "sources": {k: v for k, v in sources.items() if v},
            "warnings": warnings}


_engine: ProjectionEngine | None = None


def get_projection_engine(db=None) -> ProjectionEngine:
    global _engine
    if _engine is None:
        _engine = ProjectionEngine(db=db)
    elif db is not None and getattr(_engine, "db", None) is None:
        # The singleton is often created by a caller that had no database, and
        # depth pricing needs one. Adopt the first real handle offered rather
        # than staying blind for the process lifetime.
        _engine.db = db
    return _engine


# ==========================================================================
# MCP Tool Functions
# ==========================================================================

def _with_injuries(players: list[dict], db, season: int | None = None,
                   week: int | None = None) -> list[dict]:
    """Fill in each player's injury from the database when none was given.

    Start/sit already did this (`injury_match.lookup_injury`); the projection
    tools did not, so the same Out player projected full points here and zero
    there. An explicit status from the caller always wins.
    """
    if db is None:
        return players
    from .injury_match import lookup_injury
    from .practice_reports import lookup_practice
    from .status_carryover import windows as status_windows
    windows = status_windows(db, season, week)
    out = []
    for p in players:
        name = p.get("name") or p.get("player_name")
        injury = p.get("injury") or {}
        if not injury.get("status"):
            found = lookup_injury(db, name, p.get("team"), windows)
            if found:
                injury = {**injury, "status": found["status"], "source": found["source"]}
        # The week's real practice report, only for a designated player: that
        # is the only case it prices (see `practice_adjusted_mult`).
        if injury.get("status") and not injury.get("practice_status"):
            practice = lookup_practice(db, name, p.get("team"), season=season, week=week)
            if practice:
                injury = {**injury, "practice_status": practice["latest"],
                          "practice_pattern": practice["pattern"],
                          "practice_source": practice["source"]}
        if injury != (p.get("injury") or {}):
            p = {**p, "injury": injury}
        out.append(p)
    return out


async def _scoring_for(scoring, league_id: str | None):
    """The league's full scoring when `league_id` is given and loads, unless the
    caller asked for a different reception value; otherwise `scoring`."""
    if not league_id:
        return scoring
    try:
        from . import sleeper_tools
        league = ((await sleeper_tools.get_league(league_id)) or {}).get("league") or {}
    except Exception as e:  # a league lookup must not sink the projection
        logger.debug(f"league lookup for scoring failed: {e}")
        return scoring
    if not league:
        return scoring
    carrier = league_scoring(league)
    if scoring not in (None, "", "ppr") and resolve_scoring(scoring).rec != carrier.model.rec:
        return scoring  # an explicit, different format wins
    return carrier


def _player_id_for(db, player: dict) -> str | None:
    """The Sleeper id for a caller's player dict: given, or by name + team."""
    pid = player.get("player_id") or player.get("id")
    if pid:
        return str(pid)
    name = player.get("name") or player.get("player_name")
    team = normalize_team(player.get("team"))
    if not name or not team or not hasattr(db, "search_athletes_by_name"):
        return None
    wanted = opportunity_tools.norm_name(name)
    for row in db.search_athletes_by_name(name, limit=5) or []:
        if (isinstance(row, dict) and opportunity_tools.norm_name(row.get("full_name")) == wanted
                and normalize_team(row.get("team_id")) == team):
            return str(row.get("id"))
    return None


def _resolve_inputs(players: list, db) -> tuple[list[dict], list[dict], list[str]]:
    """``(players, unresolved, warnings)``: each input with its team and
    position filled from the athlete cache (`lineup_tools.resolve_player`).

    A bare name (a string, or a dict without team/position) used to be
    projected as it stood: no position, no team, and the engine's flat 8.0
    labelled ``model_only``. Now it is resolved first; one that cannot be is
    left out and listed in `unresolved` -- never priced as a placeholder. A
    name shared by several fantasy players is priced as the best match
    (fantasy position on a team, active, Sleeper's market rank) with a warning
    naming the others.
    """
    from .lineup_tools import resolve_player

    out, unresolved, warnings = [], [], []
    for item in players:
        p = {"name": item} if isinstance(item, str) else dict(item or {})
        name = p.get("name") or p.get("player_name")
        if p.get("team") and p.get("position"):
            out.append(p)
            continue
        who = (resolve_player(db, name, p.get("team"), p.get("position"),
                              p.get("player_id") or p.get("id"))
               if db is not None else {})
        if not who.get("team") or not who.get("position"):
            matched = bool(who.get("position") or who.get("team"))
            unresolved.append({"name": name, "team": p.get("team"),
                               "position": p.get("position"),
                               "reason": ("athlete found but not on an NFL team" if matched
                                          else "no team/position given and no athlete match")})
            continue
        if who.get("ambiguous"):
            others = ", ".join(f"{c['name']} ({c['position']}, {c['team']})"
                               for c in (who.get("candidates") or [])[1:])
            warnings.append(f"{name!r} is ambiguous — projected {who['name']} "
                            f"({who['position']}, {who['team']}); also: {others}. "
                            "Pass team/position or player_id for an exact match.")
        p.update({"name": who.get("name") or name, "team": who["team"],
                  "position": who["position"]})
        if who.get("player_id") and not p.get("player_id"):
            p["player_id"] = who["player_id"]
        out.append(p)
    if unresolved:
        warnings.append("not projected (could not resolve to a team and position): "
                        + ", ".join(str(u["name"]) for u in unresolved)
                        + " — pass team and position.")
    return out, unresolved, warnings


def _log_for_retro(db, players: list[dict], result: dict, season, week, scoring) -> None:
    """Keep these pre-kickoff projections for get_weekly_retro (never raises).

    ``project_many`` returns one projection per input, in input order, which
    is how each row gets its player's id back.
    """
    if db is None:
        return
    try:
        from .projection_store import log_projections
        rows = [
            {**proj, "player_id": _player_id_for(db, player)}
            for player, proj in zip(players, result.get("projections") or [], strict=False)
        ]
        log_projections(db, season, week, scoring, rows, source="project_players")
    except Exception as e:
        logger.debug(f"projection log skipped: {e}")


@handle_http_errors(default_data={"projections": []}, operation_name="projecting players")
async def project_players(
    players: list[dict],
    scoring: str = "ppr",
    superflex: bool = False,
    num_teams: int = 12,
    season: int | None = None,
    week: int | None = None,
    db=None,
    league_id: str | None = None,
) -> dict:
    """Project weekly fantasy points for multiple players (transparent, no scraping).

    Args:
        players: list of dicts with name, position, team, opponent, and optional
            usage {snap_percentage, usage_trend} and injury {status}. An
            opponent of "BYE" projects zero; a blank one is filled from the
            cached schedule. A player without an injury status is looked up in
            the injury tables, as start/sit does.
        scoring/superflex/num_teams: league format for the value baseline.
        league_id: Sleeper league id. When given, its full scoring_settings
            price every stat (pass TD, INT, fumbles, TE premium, bonuses, K
            distance and DEF points-allowed tiers) instead of the preset.
        season, week: the week being projected. Inferred from the NFL state
            when omitted (reported as `week_inferred`). With week > 1 the
            opportunity-based baseline is used (trailing nflverse volume,
            backtested to beat rank-bucket PPG), and the week's cached schedule
            decides byes.

    Returns: {projections:[{projected_points, floor, ceiling, confidence, on_bye,
              bye_status, breakdown, ...}], on_bye:[names], schedule_known, ...}
    """
    if not players:
        return create_error_response("No players provided", ErrorType.VALIDATION, {"projections": []})
    players, unresolved, resolve_warnings = _resolve_inputs(players, db)
    if not players:
        return create_error_response(
            "None of the players could be resolved to a team and position — pass team and "
            "position.", ErrorType.VALIDATION,
            {"projections": [], "unresolved": unresolved, "warnings": resolve_warnings})
    season, week, week_inferred = await resolve_season_week(season, week)
    engine = get_projection_engine(db)
    scoring = await _scoring_for(scoring, league_id)
    result = await engine.project_many(
        _with_injuries(players, db, season, week), scoring=scoring, superflex=superflex,
        num_teams=num_teams, season=season, week=week, db=db,
    )
    # Filed under the scoring that priced them: the league's full settings
    # when `league_id` resolved, the preset otherwise.
    _log_for_retro(db, players, result, season, week, scoring)
    # Sleeper's projection as a labelled second opinion (see sleeper_projections).
    from .sleeper_projections import attach
    await attach(result, players, season, week, scoring)
    if resolve_warnings:
        result["warnings"] = resolve_warnings + list(result.get("warnings") or [])
    return create_success_response({
        **result,
        "unresolved": unresolved,
        "season": season,
        "week": week,
        "week_inferred": week_inferred,
        "total": len(result["projections"]),
        "message": f"Projected {len(result['projections'])} players ({result.get('values_source')})",
    })


@handle_http_errors(default_data={"projection": None}, operation_name="projecting player")
async def project_player(
    player_name: str,
    position: str,
    team: str,
    opponent: str = "",
    snap_percentage: float | None = None,
    usage_trend: str | None = None,
    injury_status: str | None = None,
    scoring: str = "ppr",
    superflex: bool = False,
    season: int | None = None,
    week: int | None = None,
    wind_mph: float | None = None,
    is_dome: bool = False,
    db=None,
    league_id: str | None = None,
) -> dict:
    """Project weekly fantasy points for a single player.

    season/week are inferred from the NFL state when omitted; with week > 1
    the opportunity-based baseline is used (trailing nflverse volume,
    backtested to beat rank-bucket PPG). An opponent of "BYE" — or a team the
    cached schedule has no game for — projects zero with `on_bye` set; a blank
    opponent is filled from the schedule. Without `injury_status` the player's
    status is looked up in the injury tables. Optionally pass wind_mph /
    is_dome (e.g. from get_weather_forecast) to apply the weather factor —
    small but real in windy games; neutral otherwise. With `league_id` the
    league's full scoring_settings are used (reported as `scoring_used`).

    Returns: {projection: {projected_points, floor, ceiling, confidence, on_bye, breakdown, ...}}
    """
    player = {
        "name": player_name, "position": position, "team": team, "opponent": opponent,
        "usage": {"snap_percentage": snap_percentage, "usage_trend": usage_trend},
        "injury": {"status": injury_status, "source": "caller" if injury_status else None},
    }
    if wind_mph is not None or is_dome:
        player["weather"] = {"wind_mph": wind_mph, "is_dome": is_dome}
    season, week, week_inferred = await resolve_season_week(season, week)
    engine = get_projection_engine(db)
    scoring = await _scoring_for(scoring, league_id)
    result = await engine.project_many(_with_injuries([player], db, season, week), scoring=scoring,
                                       superflex=superflex, season=season, week=week, db=db)
    from .sleeper_projections import attach
    await attach(result, [player], season, week, scoring)
    proj = result["projections"][0] if result["projections"] else None
    if proj and proj.get("on_bye"):
        message = f"{player_name}: 0 pts — {proj.get('bye_reason')}"
    elif proj:
        message = (f"{player_name}: {proj['projected_points']} pts "
                   f"(floor {proj['floor']}, ceiling {proj['ceiling']}, {proj['confidence_level']} conf)")
    else:
        message = "No projection"
    return create_success_response({
        "projection": proj,
        "values_source": result.get("values_source"),
        "scoring_used": result.get("scoring_used"),
        "sleeper_second_opinion": result.get("sleeper_second_opinion"),
        "season": season,
        "week": week,
        "week_inferred": week_inferred,
        "message": message,
    })
