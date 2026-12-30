"""Bounded, explainable technical screening over a strict event-date universe."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from agu.universe import resolve_point_in_time_universe


@dataclass(frozen=True, slots=True)
class TechnicalCandidate:
    instrument_id: str
    name: str
    exchange: str
    board: str
    security_status: str
    trade_date: date
    close: float
    history_bars: int
    quality_status: str
    return_5d_pct: float | None
    return_20d_pct: float | None
    sma20: float | None
    sma60: float | None
    rsi14: float | None
    relative_volume20: float | None
    atr14_pct: float | None
    score: int | None
    reasons: tuple[str, ...]
    risk_flags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TechnicalScreen:
    trade_date: date
    asof: datetime
    observed_instruments: int
    eligible_instruments: int
    excluded_instruments: int
    lookback_sessions: int
    universe_instruments: int
    universe_classification_coverage_pct: float | None
    universe_data_warnings: tuple[str, ...]
    items: tuple[TechnicalCandidate, ...]


def _universe_warnings(universe) -> tuple[str, ...]:
    checks = (
        ("ambiguous_master_records_excluded", universe.ambiguous_master_count),
        ("delisted_before_trade_date_excluded", universe.delisted_count),
        ("inactive_master_status_excluded", universe.inactive_status_count),
        ("not_yet_listed_excluded", universe.not_yet_listed_count),
        ("unknown_listing_date_excluded", universe.unknown_listing_date_count),
        ("listing_date_conflicts_excluded", universe.listing_date_conflict_count),
        ("unclassified_instruments_excluded", universe.unclassified_count),
        (
            "ambiguous_classifications_excluded",
            universe.ambiguous_classification_count,
        ),
    )
    return tuple(f"{label}:{count}" for label, count in checks if count)


def calculate_technical_screen(
    connection,
    trade_date: date,
    *,
    asof: datetime,
    limit: int = 50,
    lookback_sessions: int = 120,
    exchanges: Sequence[str] | None = None,
    decision_session: date | None = None,
    allow_late_snapshot: bool = False,
) -> TechnicalScreen:
    """Calculate indicators only for an event-date universe known by the decision cutoff.

    Daily bars, instrument master, classifications, and exchange sessions are all
    resolved from immutable versions. Missing or ambiguous universe coverage is
    reported or fails closed; this remains a research shortlist, not a backtest.
    """
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if not 60 <= lookback_sessions <= 250:
        raise ValueError("lookback_sessions must be between 60 and 250")

    universe = resolve_point_in_time_universe(
        connection,
        trade_date=trade_date,
        asof=asof,
        decision_session=decision_session,
        allow_late_snapshot=allow_late_snapshot,
    )
    members = universe.members
    allowed_exchanges: set[str] | None = None
    if exchanges is not None:
        allowed_exchanges = {
            exchange.strip().upper() for exchange in exchanges if exchange.strip()
        }
        if not allowed_exchanges:
            raise ValueError("exchanges must contain at least one non-empty identifier")
        members = tuple(
            item for item in members if item.exchange in allowed_exchanges
        )
    universe_ids = [item.instrument_id for item in members]
    member_by_id = {item.instrument_id: item for item in members}
    warnings = _universe_warnings(universe)
    if exchanges is not None:
        warnings = (
            *warnings,
            "exchange_filter_applied",
            "classification_coverage_pct_refers_to_full_point_in_time_universe",
        )
    cutoff = asof.astimezone(UTC).replace(tzinfo=None)

    if not universe_ids:
        return TechnicalScreen(
            trade_date=trade_date,
            asof=asof.astimezone(UTC),
            observed_instruments=0,
            eligible_instruments=0,
            excluded_instruments=0,
            lookback_sessions=lookback_sessions,
            universe_instruments=0,
            universe_classification_coverage_pct=universe.classification_coverage_pct,
            universe_data_warnings=warnings,
            items=(),
        )

    exchange_filter = ""
    extra_params: list[object] = []
    if allowed_exchanges is not None:
        exchange_filter = "\n              AND i.exchange IN (SELECT UNNEST(?))"
        extra_params.append(sorted(allowed_exchanges))

    rows = connection.execute(
        f"""
        WITH master_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY instrument_id, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM instrument_master_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        master_snapshot AS (
            SELECT * FROM master_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        calendar_ranked AS (
            SELECT *,
                   COUNT(DISTINCT payload_hash) OVER (
                       PARTITION BY exchange, trade_date, source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange, trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS version_rank
            FROM trade_calendar_versions
            WHERE source_asof <= ? AND ingested_at <= ?
        ),
        calendar_snapshot AS (
            SELECT * FROM calendar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        exchange_sessions AS (
            SELECT exchange, trade_date,
                   ROW_NUMBER() OVER (
                       PARTITION BY exchange ORDER BY trade_date DESC
                   ) AS session_rank
            FROM calendar_snapshot
            WHERE is_open AND trade_date <= ?
        ),
        session_bounds AS (
            SELECT exchange, MIN(trade_date) AS start_date
            FROM exchange_sessions
            WHERE session_rank <= ?
            GROUP BY exchange
        ),
        bar_ranked AS (
            SELECT b.*,
                   COUNT(DISTINCT b.payload_hash) OVER (
                       PARTITION BY b.instrument_id, b.trade_date, b.source_asof
                   ) AS payload_variants,
                   ROW_NUMBER() OVER (
                       PARTITION BY b.instrument_id, b.trade_date
                       ORDER BY b.source_asof DESC, b.ingested_at DESC, b.payload_hash
                   ) AS version_rank
            FROM daily_bar_versions b
            JOIN master_snapshot i ON i.instrument_id = b.instrument_id
            JOIN session_bounds bounds ON bounds.exchange = i.exchange
            WHERE b.source_asof <= ? AND b.ingested_at <= ?
              AND b.trade_date >= bounds.start_date
              AND b.trade_date <= ?{exchange_filter}
        ),
        bar_snapshot AS (
            SELECT * FROM bar_ranked
            WHERE version_rank = 1 AND payload_variants = 1
        ),
        recent_bars AS (
            SELECT b.instrument_id, i.name, i.exchange, b.trade_date,
                   b.high, b.low, b.close, b.volume, b.turnover
            FROM bar_snapshot b
            JOIN master_snapshot i ON i.instrument_id = b.instrument_id
            JOIN exchange_sessions c
              ON c.exchange = i.exchange AND c.trade_date = b.trade_date
        ),
        lagged AS (
            SELECT *,
                   LAG(close, 1) OVER w AS previous_close,
                   LAG(close, 5) OVER w AS close_5_sessions_ago,
                   LAG(close, 20) OVER w AS close_20_sessions_ago
            FROM recent_bars
            WINDOW w AS (
                PARTITION BY instrument_id ORDER BY trade_date
            )
        ),
        changes AS (
            SELECT *,
                   CASE
                     WHEN previous_close IS NULL THEN NULL
                     WHEN close > previous_close THEN close - previous_close
                     ELSE 0
                   END AS gain,
                   CASE
                     WHEN previous_close IS NULL THEN NULL
                     WHEN close < previous_close THEN previous_close - close
                     ELSE 0
                   END AS loss,
                   CASE
                     WHEN previous_close IS NULL THEN high - low
                     ELSE GREATEST(
                       high - low,
                       ABS(high - previous_close),
                       ABS(low - previous_close)
                     )
                   END AS true_range
            FROM lagged
        ),
        features AS (
            SELECT *,
                   COUNT(*) OVER (
                       PARTITION BY instrument_id
                   ) AS history_bars,
                   CASE
                       WHEN COUNT(*) OVER (PARTITION BY instrument_id) >= 20
                       THEN AVG(close) OVER (
                           PARTITION BY instrument_id ORDER BY trade_date
                           ROWS BETWEEN 19 PRECEDING AND CURRENT ROW
                       )
                       ELSE NULL
                   END AS sma20,
                   CASE
                       WHEN COUNT(*) OVER (PARTITION BY instrument_id) >= 60
                       THEN AVG(close) OVER (
                           PARTITION BY instrument_id ORDER BY trade_date
                           ROWS BETWEEN 59 PRECEDING AND CURRENT ROW
                       )
                       ELSE NULL
                   END AS sma60,
                   AVG(volume) OVER (
                       PARTITION BY instrument_id ORDER BY trade_date
                       ROWS BETWEEN 20 PRECEDING AND 1 PRECEDING
                   ) AS average_volume20,
                   AVG(gain) OVER (
                       PARTITION BY instrument_id ORDER BY trade_date
                       ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
                   ) AS average_gain14,
                   AVG(loss) OVER (
                       PARTITION BY instrument_id ORDER BY trade_date
                       ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
                   ) AS average_loss14,
                   COUNT(gain) OVER (
                       PARTITION BY instrument_id ORDER BY trade_date
                       ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
                   ) AS rsi_observations,
                   AVG(true_range) OVER (
                       PARTITION BY instrument_id ORDER BY trade_date
                       ROWS BETWEEN 13 PRECEDING AND CURRENT ROW
                   ) AS average_true_range14
            FROM changes
        ),
        latest AS (
            SELECT *,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id ORDER BY trade_date DESC
                   ) AS latest_rank
            FROM features
        )
        SELECT instrument_id, name, exchange, trade_date, close, history_bars,
               close_5_sessions_ago, close_20_sessions_ago, sma20, sma60,
               average_volume20, average_gain14, average_loss14,
               rsi_observations, average_true_range14, volume
        FROM latest
        WHERE latest_rank = 1
        ORDER BY instrument_id
        """,
        [
            cutoff,
            cutoff,
            cutoff,
            cutoff,
            trade_date,
            lookback_sessions,
            cutoff,
            cutoff,
            trade_date,
            *extra_params,
        ],
    ).fetchall()

    rows = [row for row in rows if row[0] in member_by_id]

    candidates: list[TechnicalCandidate] = []
    eligible = 0
    for row in rows:
        (
            instrument_id,
            name,
            exchange,
            latest_date,
            close,
            history_bars,
            close_5,
            close_20,
            sma20,
            sma60,
            average_volume20,
            average_gain14,
            average_loss14,
            rsi_observations,
            average_true_range14,
            volume,
        ) = row
        close_value = float(close)
        return_5d = (
            None if close_5 is None else (close_value / float(close_5) - 1) * 100
        )
        return_20d = (
            None if close_20 is None else (close_value / float(close_20) - 1) * 100
        )
        sma20_value = None if sma20 is None else float(sma20)
        sma60_value = None if sma60 is None else float(sma60)
        relative_volume = (
            None
            if average_volume20 is None or float(average_volume20) <= 0
            else int(volume) / float(average_volume20)
        )
        rsi = None
        if rsi_observations >= 14:
            gain = float(average_gain14 or 0)
            loss = float(average_loss14 or 0)
            rsi = (
                50.0
                if gain == 0 and loss == 0
                else 100.0
                if loss == 0
                else 100 - 100 / (1 + gain / loss)
            )
        atr_pct = (
            None
            if average_true_range14 is None or close_value <= 0
            else float(average_true_range14) / close_value * 100
        )

        quality = "ready"
        if int(history_bars) < 60:
            quality = "insufficient_history"
        elif latest_date != trade_date:
            quality = "stale_latest_bar"

        score = None
        reasons: list[str] = []
        risk_flags: list[str] = []
        member = member_by_id[instrument_id]
        if quality == "ready":
            eligible += 1
            score = 0
            if sma20_value is not None and sma60_value is not None:
                if close_value > sma20_value > sma60_value:
                    score += 2
                    reasons.append("close_above_rising_average_stack")
                elif close_value > sma20_value:
                    score += 1
                    reasons.append("close_above_sma20")
                elif close_value < sma20_value < sma60_value:
                    score -= 2
                    reasons.append("close_below_falling_average_stack")
            if return_20d is not None:
                if return_20d >= 5:
                    score += 2
                    reasons.append("positive_20_session_momentum")
                elif return_20d > 0:
                    score += 1
                    reasons.append("positive_20_session_return")
                elif return_20d < 0:
                    score -= 1
                    reasons.append("negative_20_session_return")
            if return_5d is not None:
                if return_5d > 0:
                    score += 1
                    reasons.append("positive_5_session_momentum")
                elif return_5d < 0:
                    score -= 1
                    reasons.append("negative_5_session_return")
            if relative_volume is not None:
                if relative_volume >= 1.5:
                    score += 1
                    reasons.append("volume_above_20_session_average")
                elif relative_volume < 0.7:
                    score -= 1
                    reasons.append("volume_below_20_session_average")
            if rsi is not None:
                if 50 <= rsi <= 70:
                    score += 1
                    reasons.append("rsi_in_positive_momentum_band")
                elif rsi > 80:
                    score -= 1
                    risk_flags.append("rsi_overbought")
                elif rsi < 30:
                    risk_flags.append("rsi_oversold")
            if atr_pct is not None and atr_pct >= 8:
                risk_flags.append("high_14_session_atr")
        else:
            risk_flags.append(quality)
        if member.security_status.upper() in {
            "ST", "*ST", "RISK_WARNING", "DELISTING"
        }:
            risk_flags.append("special_treatment_or_risk_status")

        candidates.append(
            TechnicalCandidate(
                instrument_id=instrument_id,
                name=name,
                exchange=exchange,
                board=member.board,
                security_status=member.security_status,
                trade_date=latest_date,
                close=close_value,
                history_bars=int(history_bars),
                quality_status=quality,
                return_5d_pct=return_5d,
                return_20d_pct=return_20d,
                sma20=sma20_value,
                sma60=sma60_value,
                rsi14=rsi,
                relative_volume20=relative_volume,
                atr14_pct=atr_pct,
                score=score,
                reasons=tuple(reasons),
                risk_flags=tuple(risk_flags),
            )
        )

    candidates.sort(
        key=lambda item: (
            item.score is None,
            -(item.score if item.score is not None else 0),
            -(
                item.return_20d_pct
                if item.return_20d_pct is not None
                else -10_000
            ),
            item.instrument_id,
        )
    )
    return TechnicalScreen(
        trade_date=trade_date,
        asof=asof.astimezone(UTC),
        observed_instruments=len(rows),
        eligible_instruments=eligible,
        excluded_instruments=len(members) - eligible,
        lookback_sessions=lookback_sessions,
        universe_instruments=len(members),
        universe_classification_coverage_pct=universe.classification_coverage_pct,
        universe_data_warnings=warnings,
        items=tuple(candidates[:limit]),
    )
