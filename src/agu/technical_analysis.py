"""Deterministic point-in-time stock technical analysis and chart-pattern engine."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime

import duckdb

from agu.adjustments import AdjustmentFactorVersion, apply_forward_adjustment_asof

_DISCLAIMER = (
    "Deterministic rule-based technical indicators and pattern labels computed from "
    "local point-in-time OHLCV bars; research aid only, not a trading signal or price forecast."
)


@dataclass(frozen=True, slots=True)
class TechnicalIndicatorPoint:
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int
    turnover: float | None
    change_pct: float | None
    ma5: float | None
    ma10: float | None
    ma20: float | None
    ma60: float | None
    macd_dif: float | None
    macd_dea: float | None
    macd_hist: float | None
    rsi14: float | None
    kdj_k: float | None
    kdj_d: float | None
    kdj_j: float | None
    boll_upper: float | None
    boll_mid: float | None
    boll_lower: float | None
    boll_bandwidth_pct: float | None
    atr14: float | None
    atr14_pct: float | None
    vol_ma5: float | None
    vol_ma20: float | None
    volume_ratio_20: float | None


@dataclass(frozen=True, slots=True)
class TechnicalSignal:
    code: str
    name: str
    category: str
    direction: str
    evidence: dict[str, float | int | str | bool]


@dataclass(frozen=True, slots=True)
class PriceLevel:
    kind: str
    price: float
    distance_pct: float
    basis: str
    reference_date: date | None


@dataclass(frozen=True, slots=True)
class RelativeStrengthSummary:
    benchmark_index_id: str | None
    available: bool
    aligned_sessions: int
    rs_5d_pct: float | None
    rs_20d_pct: float | None
    rs_60d_pct: float | None
    unavailable_reason: str | None


@dataclass(frozen=True, slots=True)
class TechnicalAnalysisSnapshot:
    instrument_id: str
    instrument_name: str | None
    exchange: str | None
    source: str | None
    requested_trade_date: date
    latest_trade_date: date | None
    asof: datetime
    lookback_sessions: int
    observed_bars: int
    ambiguous_keys: int
    data_quality: str
    latest: TechnicalIndicatorPoint | None
    return_5d_pct: float | None
    return_20d_pct: float | None
    return_60d_pct: float | None
    relative_strength: RelativeStrengthSummary
    signals: tuple[TechnicalSignal, ...]
    support_levels: tuple[PriceLevel, ...]
    resistance_levels: tuple[PriceLevel, ...]
    series: tuple[TechnicalIndicatorPoint, ...]
    warnings: tuple[str, ...]
    disclaimer: str = _DISCLAIMER


def _round_opt(value: float | None, digits: int = 4) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, digits)


def _compute_ema(values: list[float], period: int) -> list[float]:
    alpha = 2.0 / (period + 1)
    result: list[float] = []
    ema = values[0]
    for value in values:
        ema = alpha * value + (1.0 - alpha) * ema
        result.append(ema)
    return result


def _load_instrument_meta(
    connection: duckdb.DuckDBPyConnection,
    instrument_id: str,
    cutoff: datetime,
) -> tuple[str | None, str | None]:
    has_versioned = int(
        connection.execute(
            "SELECT COUNT(*) FROM instrument_master_versions WHERE instrument_id = ?",
            [instrument_id],
        ).fetchone()[0]
    ) > 0
    if has_versioned:
        row = connection.execute(
            """
            WITH eligible AS (
                SELECT name, exchange, source_asof, ingested_at, payload_hash
                FROM instrument_master_versions
                WHERE instrument_id = ?
                  AND source_asof <= ?
                  AND ingested_at <= ?
            ),
            ranked AS (
                SELECT name, exchange,
                       COUNT(DISTINCT payload_hash) OVER (PARTITION BY source_asof) AS variants,
                       ROW_NUMBER() OVER (
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM eligible
            )
            SELECT name, exchange FROM ranked WHERE rn = 1 AND variants = 1
            """,
            [instrument_id, cutoff, cutoff],
        ).fetchone()
        if row is not None:
            return str(row[0]), str(row[1])
    row = connection.execute(
        "SELECT name, exchange FROM instrument_master WHERE instrument_id = ?",
        [instrument_id],
    ).fetchone()
    if row is not None:
        return str(row[0]), str(row[1])
    return None, None


def _load_daily_bars_pit(
    connection: duckdb.DuckDBPyConnection,
    *,
    instrument_id: str,
    trade_date: date,
    cutoff: datetime,
    lookback_sessions: int,
    source: str | None,
) -> tuple[list[tuple], int, list[str]]:
    warnings: list[str] = []
    source_filter = ""
    source_params: list[object] = []
    if source is not None:
        source_filter = " AND source = ?"
        source_params.append(source)

    version_count = int(
        connection.execute(
            f"SELECT COUNT(*) FROM daily_bar_versions WHERE instrument_id = ?{source_filter}",
            [instrument_id, *source_params],
        ).fetchone()[0]
    )
    if version_count > 0:
        base_sql = f"""
            WITH eligible AS (
                SELECT trade_date, open, high, low, close, volume, turnover,
                       source, source_asof, payload_hash
                FROM daily_bar_versions
                WHERE instrument_id = ?
                  AND trade_date <= ?
                  AND source_asof <= ?
                  AND ingested_at <= ?{source_filter}
            ),
            latest_ts AS (
                SELECT trade_date, MAX(source_asof) AS latest_asof
                FROM eligible
                GROUP BY trade_date
            ),
            variants AS (
                SELECT e.trade_date, COUNT(DISTINCT e.payload_hash) AS variant_count
                FROM eligible e
                JOIN latest_ts t
                  ON t.trade_date = e.trade_date AND t.latest_asof = e.source_asof
                GROUP BY e.trade_date
            )
        """
        params: list[object] = [instrument_id, trade_date, cutoff, cutoff, *source_params]
        ambiguous_keys = int(
            connection.execute(
                base_sql + "SELECT COUNT(*) FROM variants WHERE variant_count > 1",
                params,
            ).fetchone()[0]
        )
        if ambiguous_keys > 0:
            warnings.append(f"ambiguous_daily_bar_versions_excluded:{ambiguous_keys}")

        rows = connection.execute(
            base_sql
            + """
            SELECT e.trade_date, e.open, e.high, e.low, e.close, e.volume, e.turnover
            FROM eligible e
            JOIN latest_ts t
              ON t.trade_date = e.trade_date AND t.latest_asof = e.source_asof
            JOIN variants v
              ON v.trade_date = e.trade_date AND v.variant_count = 1
            ORDER BY e.trade_date DESC
            LIMIT ?
            """,
            [*params, lookback_sessions],
        ).fetchall()
        rows.reverse()
        return rows, ambiguous_keys, warnings

    warnings.append("canonical_daily_bars_fallback_used")
    rows = connection.execute(
        f"""
        SELECT trade_date, open, high, low, close, volume, turnover
        FROM daily_bars
        WHERE instrument_id = ?
          AND trade_date <= ?
          AND source_asof IS NOT NULL
          AND source_asof <= ?{source_filter}
        ORDER BY trade_date DESC
        LIMIT ?
        """,
        [instrument_id, trade_date, cutoff, *source_params, lookback_sessions],
    ).fetchall()
    rows.reverse()
    return rows, 0, warnings


def _load_benchmark_closes(
    connection: duckdb.DuckDBPyConnection,
    *,
    index_id: str,
    trade_date: date,
    cutoff: datetime,
    lookback_sessions: int,
) -> tuple[dict[date, float], str | None]:
    has_versioned = int(
        connection.execute(
            "SELECT COUNT(*) FROM index_daily_bar_versions WHERE index_id = ?",
            [index_id],
        ).fetchone()[0]
    ) > 0
    if has_versioned:
        rows = connection.execute(
            """
            WITH eligible AS (
                SELECT trade_date, close, source_asof, payload_hash
                FROM index_daily_bar_versions
                WHERE index_id = ?
                  AND trade_date <= ?
                  AND source_asof <= ?
                  AND ingested_at <= ?
            ),
            latest_ts AS (
                SELECT trade_date, MAX(source_asof) AS latest_asof
                FROM eligible
                GROUP BY trade_date
            ),
            variants AS (
                SELECT e.trade_date, COUNT(DISTINCT e.payload_hash) AS variant_count
                FROM eligible e
                JOIN latest_ts t
                  ON t.trade_date = e.trade_date AND t.latest_asof = e.source_asof
                GROUP BY e.trade_date
            )
            SELECT e.trade_date, e.close
            FROM eligible e
            JOIN latest_ts t
              ON t.trade_date = e.trade_date AND t.latest_asof = e.source_asof
            JOIN variants v
              ON v.trade_date = e.trade_date AND v.variant_count = 1
            ORDER BY e.trade_date DESC
            LIMIT ?
            """,
            [index_id, trade_date, cutoff, cutoff, lookback_sessions],
        ).fetchall()
        if rows:
            return {r[0]: float(r[1]) for r in rows}, None

    rows = connection.execute(
        """
        SELECT trade_date, close
        FROM index_daily_bars
        WHERE index_id = ?
          AND trade_date <= ?
          AND source_asof IS NOT NULL
          AND source_asof <= ?
        ORDER BY trade_date DESC
        LIMIT ?
        """,
        [index_id, trade_date, cutoff, lookback_sessions],
    ).fetchall()
    if not rows:
        return {}, "benchmark_index_data_unavailable"
    return {r[0]: float(r[1]) for r in rows}, None


def _compute_indicator_series(rows: list[tuple]) -> list[TechnicalIndicatorPoint]:
    n = len(rows)
    dates = [row[0] for row in rows]
    opens = [float(row[1]) for row in rows]
    highs = [float(row[2]) for row in rows]
    lows = [float(row[3]) for row in rows]
    closes = [float(row[4]) for row in rows]
    volumes = [int(row[5]) for row in rows]
    turnovers = [None if row[6] is None else float(row[6]) for row in rows]

    ema12 = _compute_ema(closes, 12)
    ema26 = _compute_ema(closes, 26)
    dif_raw = [a - b for a, b in zip(ema12, ema26, strict=True)]
    dea_raw = _compute_ema(dif_raw, 9)

    gains = [0.0]
    losses = [0.0]
    true_ranges = [highs[0] - lows[0]]
    for i in range(1, n):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))
        true_ranges.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )

    rsi_values: list[float | None] = [None] * n
    if n > 14:
        avg_gain = sum(gains[1:15]) / 14.0
        avg_loss = sum(losses[1:15]) / 14.0
        for i in range(14, n):
            if i > 14:
                avg_gain = (avg_gain * 13.0 + gains[i]) / 14.0
                avg_loss = (avg_loss * 13.0 + losses[i]) / 14.0
            if avg_gain == 0.0 and avg_loss == 0.0:
                rsi_values[i] = 50.0
            elif avg_loss == 0.0:
                rsi_values[i] = 100.0
            else:
                rsi_values[i] = 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)

    kdj_k_values: list[float | None] = [None] * n
    kdj_d_values: list[float | None] = [None] * n
    kdj_j_values: list[float | None] = [None] * n
    prev_k = 50.0
    prev_d = 50.0
    for i in range(n):
        if i >= 8:
            low_9 = min(lows[i - 8 : i + 1])
            high_9 = max(highs[i - 8 : i + 1])
            rsv = 50.0 if high_9 == low_9 else (closes[i] - low_9) / (high_9 - low_9) * 100.0
            cur_k = (2.0 / 3.0) * prev_k + (1.0 / 3.0) * rsv
            cur_d = (2.0 / 3.0) * prev_d + (1.0 / 3.0) * cur_k
            cur_j = 3.0 * cur_k - 2.0 * cur_d
            prev_k = cur_k
            prev_d = cur_d
            kdj_k_values[i] = cur_k
            kdj_d_values[i] = cur_d
            kdj_j_values[i] = cur_j

    points: list[TechnicalIndicatorPoint] = []
    for i in range(n):
        close = closes[i]
        change_pct = None if i == 0 or closes[i - 1] <= 0 else (close / closes[i - 1] - 1.0) * 100
        ma5 = sum(closes[i - 4 : i + 1]) / 5.0 if i >= 4 else None
        ma10 = sum(closes[i - 9 : i + 1]) / 10.0 if i >= 9 else None
        ma20 = sum(closes[i - 19 : i + 1]) / 20.0 if i >= 19 else None
        ma60 = sum(closes[i - 59 : i + 1]) / 60.0 if i >= 59 else None

        macd_dif = dif_raw[i] if i >= 25 else None
        macd_dea = dea_raw[i] if i >= 25 else None
        macd_hist = 2.0 * (dif_raw[i] - dea_raw[i]) if i >= 25 else None

        boll_mid: float | None = None
        boll_upper: float | None = None
        boll_lower: float | None = None
        boll_bw: float | None = None
        if i >= 19 and ma20 is not None:
            window = closes[i - 19 : i + 1]
            variance = sum((v - ma20) ** 2 for v in window) / 20.0
            sd = math.sqrt(variance)
            boll_mid = ma20
            boll_upper = ma20 + 2.0 * sd
            boll_lower = ma20 - 2.0 * sd
            boll_bw = ((boll_upper - boll_lower) / boll_mid * 100.0) if boll_mid > 0 else None

        atr14 = sum(true_ranges[i - 13 : i + 1]) / 14.0 if i >= 13 else None
        atr14_pct = (atr14 / close * 100.0) if atr14 is not None and close > 0 else None

        vol_ma5 = sum(volumes[i - 4 : i + 1]) / 5.0 if i >= 4 else None
        vol_ma20 = sum(volumes[i - 19 : i + 1]) / 20.0 if i >= 19 else None
        prev_vol_avg20 = sum(volumes[i - 20 : i]) / 20.0 if i >= 20 else None
        vol_ratio_20 = (
            volumes[i] / prev_vol_avg20
            if prev_vol_avg20 is not None and prev_vol_avg20 > 0
            else None
        )

        points.append(
            TechnicalIndicatorPoint(
                trade_date=dates[i],
                open=round(opens[i], 4),
                high=round(highs[i], 4),
                low=round(lows[i], 4),
                close=round(close, 4),
                volume=volumes[i],
                turnover=_round_opt(turnovers[i], 2),
                change_pct=_round_opt(change_pct, 2),
                ma5=_round_opt(ma5),
                ma10=_round_opt(ma10),
                ma20=_round_opt(ma20),
                ma60=_round_opt(ma60),
                macd_dif=_round_opt(macd_dif),
                macd_dea=_round_opt(macd_dea),
                macd_hist=_round_opt(macd_hist),
                rsi14=_round_opt(rsi_values[i], 2),
                kdj_k=_round_opt(kdj_k_values[i], 2),
                kdj_d=_round_opt(kdj_d_values[i], 2),
                kdj_j=_round_opt(kdj_j_values[i], 2),
                boll_upper=_round_opt(boll_upper),
                boll_mid=_round_opt(boll_mid),
                boll_lower=_round_opt(boll_lower),
                boll_bandwidth_pct=_round_opt(boll_bw, 2),
                atr14=_round_opt(atr14),
                atr14_pct=_round_opt(atr14_pct, 2),
                vol_ma5=_round_opt(vol_ma5, 0),
                vol_ma20=_round_opt(vol_ma20, 0),
                volume_ratio_20=_round_opt(vol_ratio_20, 2),
            )
        )
    return points


def _detect_signals(series: list[TechnicalIndicatorPoint]) -> tuple[TechnicalSignal, ...]:
    if not series:
        return ()
    cur = series[-1]
    prev = series[-2] if len(series) >= 2 else None
    signals: list[TechnicalSignal] = []

    # Trend / Moving averages
    if (
        cur.ma5 is not None
        and cur.ma10 is not None
        and cur.ma20 is not None
        and cur.ma5 > cur.ma10 > cur.ma20
        and (cur.ma60 is None or cur.ma20 > cur.ma60)
    ):
        signals.append(
            TechnicalSignal(
                code="ma_bullish_alignment",
                name="均线多头排列",
                category="trend",
                direction="bullish",
                evidence={
                    "ma5": cur.ma5,
                    "ma10": cur.ma10,
                    "ma20": cur.ma20,
                    "ma60": cur.ma60 if cur.ma60 is not None else "n/a",
                },
            )
        )
    elif (
        cur.ma5 is not None
        and cur.ma10 is not None
        and cur.ma20 is not None
        and cur.ma5 < cur.ma10 < cur.ma20
        and (cur.ma60 is None or cur.ma20 < cur.ma60)
    ):
        signals.append(
            TechnicalSignal(
                code="ma_bearish_alignment",
                name="均线空头排列",
                category="trend",
                direction="bearish",
                evidence={
                    "ma5": cur.ma5,
                    "ma10": cur.ma10,
                    "ma20": cur.ma20,
                    "ma60": cur.ma60 if cur.ma60 is not None else "n/a",
                },
            )
        )

    if cur.ma5 is not None and cur.ma10 is not None and cur.ma20 is not None and cur.close > 0:
        spread_pct = (max(cur.ma5, cur.ma10, cur.ma20) - min(cur.ma5, cur.ma10, cur.ma20))
        spread_pct = spread_pct / cur.close * 100.0
        if spread_pct <= 2.5:
            signals.append(
                TechnicalSignal(
                    code="ma_convergence",
                    name="均线粘合",
                    category="trend",
                    direction="neutral",
                    evidence={"spread_pct": round(spread_pct, 2)},
                )
            )

    # Breakout / Range / Pullback
    if len(series) >= 21:
        prior_20 = series[-21:-1]
        prior_high_20 = max(item.high for item in prior_20)
        prior_low_20 = min(item.low for item in prior_20)
        if cur.close > prior_high_20:
            vol_ok = cur.volume_ratio_20 is not None and cur.volume_ratio_20 >= 1.5
            signals.append(
                TechnicalSignal(
                    code="breakout_20d_high",
                    name="放量突破20日新高" if vol_ok else "突破20日新高",
                    category="breakout",
                    direction="bullish",
                    evidence={
                        "close": cur.close,
                        "prior_20d_high": prior_high_20,
                        "volume_confirmed": vol_ok,
                    },
                )
            )
        elif cur.close < prior_low_20:
            signals.append(
                TechnicalSignal(
                    code="breakdown_20d_low",
                    name="跌破20日新低",
                    category="breakout",
                    direction="bearish",
                    evidence={"close": cur.close, "prior_20d_low": prior_low_20},
                )
            )

    if cur.ma20 is not None and cur.ma20 > 0:
        dist_ma20 = (cur.close / cur.ma20 - 1.0) * 100.0
        ma20_rising = (
            len(series) >= 6
            and series[-6].ma20 is not None
            and cur.ma20 > series[-6].ma20
        )
        if ma20_rising and cur.low <= cur.ma20 * 1.015 and cur.close >= cur.ma20 * 0.99:
            signals.append(
                TechnicalSignal(
                    code="uptrend_pullback_ma20",
                    name="上升趋势回踩MA20",
                    category="breakout",
                    direction="bullish",
                    evidence={"ma20": cur.ma20, "distance_pct": round(dist_ma20, 2)},
                )
            )

    if cur.boll_bandwidth_pct is not None and cur.boll_bandwidth_pct <= 8.0:
        signals.append(
            TechnicalSignal(
                code="bollinger_squeeze",
                name="布林带收口",
                category="breakout",
                direction="neutral",
                evidence={"bandwidth_pct": cur.boll_bandwidth_pct},
            )
        )
    if cur.boll_upper is not None and cur.close > cur.boll_upper:
        signals.append(
            TechnicalSignal(
                code="bollinger_upper_breakout",
                name="突破布林上轨",
                category="breakout",
                direction="bullish",
                evidence={"close": cur.close, "boll_upper": cur.boll_upper},
            )
        )
    elif cur.boll_lower is not None and cur.close < cur.boll_lower:
        signals.append(
            TechnicalSignal(
                code="bollinger_lower_breakout",
                name="跌破布林下轨",
                category="breakout",
                direction="bearish",
                evidence={"close": cur.close, "boll_lower": cur.boll_lower},
            )
        )

    # Volume-price
    if cur.volume_ratio_20 is not None:
        if cur.volume_ratio_20 >= 1.8 and cur.change_pct is not None and cur.change_pct > 0:
            signals.append(
                TechnicalSignal(
                    code="volume_surge_up",
                    name="放量上涨",
                    category="volume_price",
                    direction="bullish",
                    evidence={"volume_ratio_20": cur.volume_ratio_20, "change_pct": cur.change_pct},
                )
            )
        elif cur.volume_ratio_20 >= 1.8 and cur.change_pct is not None and cur.change_pct < 0:
            signals.append(
                TechnicalSignal(
                    code="volume_surge_down",
                    name="放量下跌",
                    category="volume_price",
                    direction="bearish",
                    evidence={"volume_ratio_20": cur.volume_ratio_20, "change_pct": cur.change_pct},
                )
            )
        elif cur.volume_ratio_20 <= 0.65:
            signals.append(
                TechnicalSignal(
                    code="volume_dry_up",
                    name="显著缩量",
                    category="volume_price",
                    direction="neutral",
                    evidence={"volume_ratio_20": cur.volume_ratio_20},
                )
            )

    # Oscillators
    if (
        prev is not None
        and cur.macd_dif is not None
        and cur.macd_dea is not None
        and prev.macd_dif is not None
        and prev.macd_dea is not None
    ):
        if prev.macd_dif <= prev.macd_dea and cur.macd_dif > cur.macd_dea:
            signals.append(
                TechnicalSignal(
                    code="macd_golden_cross",
                    name="MACD 金叉",
                    category="oscillator",
                    direction="bullish",
                    evidence={"dif": cur.macd_dif, "dea": cur.macd_dea},
                )
            )
        elif prev.macd_dif >= prev.macd_dea and cur.macd_dif < cur.macd_dea:
            signals.append(
                TechnicalSignal(
                    code="macd_death_cross",
                    name="MACD 死叉",
                    category="oscillator",
                    direction="bearish",
                    evidence={"dif": cur.macd_dif, "dea": cur.macd_dea},
                )
            )

    if (
        prev is not None
        and cur.kdj_k is not None
        and cur.kdj_d is not None
        and prev.kdj_k is not None
        and prev.kdj_d is not None
    ):
        if prev.kdj_k <= prev.kdj_d and cur.kdj_k > cur.kdj_d and cur.kdj_k < 35:
            signals.append(
                TechnicalSignal(
                    code="kdj_oversold_golden_cross",
                    name="KDJ 低位金叉",
                    category="oscillator",
                    direction="bullish",
                    evidence={"k": cur.kdj_k, "d": cur.kdj_d},
                )
            )
        elif prev.kdj_k >= prev.kdj_d and cur.kdj_k < cur.kdj_d and cur.kdj_k > 65:
            signals.append(
                TechnicalSignal(
                    code="kdj_overbought_death_cross",
                    name="KDJ 高位死叉",
                    category="oscillator",
                    direction="bearish",
                    evidence={"k": cur.kdj_k, "d": cur.kdj_d},
                )
            )

    if cur.rsi14 is not None:
        if cur.rsi14 >= 75:
            signals.append(
                TechnicalSignal(
                    code="rsi_overbought",
                    name="RSI 超买",
                    category="oscillator",
                    direction="bearish",
                    evidence={"rsi14": cur.rsi14},
                )
            )
        elif cur.rsi14 <= 25:
            signals.append(
                TechnicalSignal(
                    code="rsi_oversold",
                    name="RSI 超卖",
                    category="oscillator",
                    direction="bullish",
                    evidence={"rsi14": cur.rsi14},
                )
            )

    # Candlestick patterns
    if prev is not None:
        prev_body_low = min(prev.open, prev.close)
        prev_body_high = max(prev.open, prev.close)
        cur_body_low = min(cur.open, cur.close)
        cur_body_high = max(cur.open, cur.close)
        if (
            prev.close < prev.open
            and cur.close > cur.open
            and cur_body_low <= prev_body_low
            and cur_body_high >= prev_body_high
        ):
            signals.append(
                TechnicalSignal(
                    code="bullish_engulfing",
                    name="看涨吞没",
                    category="candlestick",
                    direction="bullish",
                    evidence={"open": cur.open, "close": cur.close},
                )
            )
        elif (
            prev.close > prev.open
            and cur.close < cur.open
            and cur_body_low <= prev_body_low
            and cur_body_high >= prev_body_high
        ):
            signals.append(
                TechnicalSignal(
                    code="bearish_engulfing",
                    name="看跌吞没",
                    category="candlestick",
                    direction="bearish",
                    evidence={"open": cur.open, "close": cur.close},
                )
            )
        if cur.low > prev.high:
            signals.append(
                TechnicalSignal(
                    code="gap_up",
                    name="向上跳空缺口",
                    category="candlestick",
                    direction="bullish",
                    evidence={"gap_low": prev.high, "gap_high": cur.low},
                )
            )
        elif cur.high < prev.low:
            signals.append(
                TechnicalSignal(
                    code="gap_down",
                    name="向下跳空缺口",
                    category="candlestick",
                    direction="bearish",
                    evidence={"gap_high": prev.low, "gap_low": cur.high},
                )
            )

    day_range = cur.high - cur.low
    if day_range > 0:
        body = abs(cur.close - cur.open)
        lower_shadow = min(cur.open, cur.close) - cur.low
        if lower_shadow >= 2.0 * max(body, day_range * 0.05) and lower_shadow / day_range >= 0.55:
            signals.append(
                TechnicalSignal(
                    code="long_lower_shadow",
                    name="长下影线",
                    category="candlestick",
                    direction="bullish",
                    evidence={"lower_shadow_ratio": round(lower_shadow / day_range, 2)},
                )
            )

    return tuple(signals)


def _dedupe_levels(candidates: list[PriceLevel], *, max_items: int = 3) -> tuple[PriceLevel, ...]:
    selected: list[PriceLevel] = []
    for item in candidates:
        if any(abs(item.price - existing.price) / existing.price <= 0.01 for existing in selected):
            continue
        selected.append(item)
        if len(selected) >= max_items:
            break
    return tuple(selected)


def _extract_support_resistance(
    series: list[TechnicalIndicatorPoint],
) -> tuple[tuple[PriceLevel, ...], tuple[PriceLevel, ...]]:
    if not series:
        return (), ()
    cur = series[-1]
    latest_close = cur.close
    if latest_close <= 0:
        return (), ()

    supports: list[PriceLevel] = []
    resistances: list[PriceLevel] = []

    recent = series[-60:]
    for i in range(2, len(recent) - 2):
        bar = recent[i]
        window = recent[i - 2 : i + 3]
        if bar.low == min(item.low for item in window):
            dist = (bar.low / latest_close - 1.0) * 100.0
            if bar.low < latest_close * 0.998:
                supports.append(
                    PriceLevel("support", round(bar.low, 4), round(dist, 2), "pivot_low",
                               bar.trade_date)
                )
            elif bar.low > latest_close * 1.002:
                resistances.append(
                    PriceLevel("resistance", round(bar.low, 4), round(dist, 2), "pivot_low",
                               bar.trade_date)
                )
        if bar.high == max(item.high for item in window):
            dist = (bar.high / latest_close - 1.0) * 100.0
            if bar.high > latest_close * 1.002:
                resistances.append(
                    PriceLevel("resistance", round(bar.high, 4), round(dist, 2), "pivot_high",
                               bar.trade_date)
                )
            elif bar.high < latest_close * 0.998:
                supports.append(
                    PriceLevel("support", round(bar.high, 4), round(dist, 2), "pivot_high",
                               bar.trade_date)
                )

    for label, ma_val in (("ma20", cur.ma20), ("ma60", cur.ma60)):
        if ma_val is None:
            continue
        dist = (ma_val / latest_close - 1.0) * 100.0
        if ma_val < latest_close * 0.998:
            supports.append(
                PriceLevel("support", round(ma_val, 4), round(dist, 2), label, cur.trade_date)
            )
        elif ma_val > latest_close * 1.002:
            resistances.append(
                PriceLevel("resistance", round(ma_val, 4), round(dist, 2), label, cur.trade_date)
            )

    if len(series) >= 21:
        prior_20 = series[-21:-1]
        low_bar = min(prior_20, key=lambda item: item.low)
        high_bar = max(prior_20, key=lambda item: item.high)
        if low_bar.low < latest_close * 0.998:
            dist = (low_bar.low / latest_close - 1.0) * 100.0
            supports.append(
                PriceLevel("support", round(low_bar.low, 4), round(dist, 2), "prior_20d_low",
                           low_bar.trade_date)
            )
        if high_bar.high > latest_close * 1.002:
            dist = (high_bar.high / latest_close - 1.0) * 100.0
            resistances.append(
                PriceLevel("resistance", round(high_bar.high, 4), round(dist, 2), "prior_20d_high",
                           high_bar.trade_date)
            )

    supports.sort(key=lambda item: item.price, reverse=True)
    resistances.sort(key=lambda item: item.price)
    return _dedupe_levels(supports, max_items=3), _dedupe_levels(resistances, max_items=3)


def _compute_relative_strength(
    series: list[TechnicalIndicatorPoint],
    benchmark_index_id: str | None,
    benchmark_closes: dict[date, float],
    unavailable_reason: str | None,
) -> RelativeStrengthSummary:
    if not benchmark_index_id:
        return RelativeStrengthSummary(
            benchmark_index_id=None,
            available=False,
            aligned_sessions=0,
            rs_5d_pct=None,
            rs_20d_pct=None,
            rs_60d_pct=None,
            unavailable_reason="benchmark_not_requested",
        )
    aligned = [
        (point.close, benchmark_closes[point.trade_date])
        for point in series
        if point.trade_date in benchmark_closes and benchmark_closes[point.trade_date] > 0
    ]
    count = len(aligned)
    if count < 6:
        return RelativeStrengthSummary(
            benchmark_index_id=benchmark_index_id,
            available=False,
            aligned_sessions=count,
            rs_5d_pct=None,
            rs_20d_pct=None,
            rs_60d_pct=None,
            unavailable_reason=unavailable_reason or "insufficient_aligned_sessions",
        )

    def _rs(offset: int) -> float | None:
        if count <= offset:
            return None
        s_ret = (aligned[-1][0] / aligned[-(offset + 1)][0] - 1.0) * 100.0
        b_ret = (aligned[-1][1] / aligned[-(offset + 1)][1] - 1.0) * 100.0
        return round(s_ret - b_ret, 2)

    return RelativeStrengthSummary(
        benchmark_index_id=benchmark_index_id,
        available=True,
        aligned_sessions=count,
        rs_5d_pct=_rs(5),
        rs_20d_pct=_rs(20),
        rs_60d_pct=_rs(60),
        unavailable_reason=None,
    )


def _apply_pit_adjustment_if_available(
    connection: duckdb.DuckDBPyConnection,
    instrument_id: str,
    rows: list[tuple],
    *,
    cutoff: datetime,
    warnings: list[str],
) -> list[tuple]:
    if not rows:
        return rows
    has_table = int(
        connection.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = 'main' AND table_name = 'adjustment_factor_versions'
            """
        ).fetchone()[0]
    )
    if not has_table:
        warnings.append("unadjusted_prices_no_factor")
        return rows
    start_d, end_d = rows[0][0], rows[-1][0]
    f_rows = connection.execute(
        """
        WITH eligible AS (
            SELECT trade_date, adj_factor, source, source_asof, ingested_at, payload_hash,
                   ROW_NUMBER() OVER (
                       PARTITION BY trade_date
                       ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                   ) AS rn
            FROM adjustment_factor_versions
            WHERE instrument_id = ?
              AND trade_date <= ?
              AND source_asof <= ?
              AND ingested_at <= ?
        )
        SELECT trade_date, adj_factor, source, source_asof, ingested_at, payload_hash
        FROM eligible
        WHERE rn = 1
        ORDER BY trade_date
        """,
        [instrument_id, end_d, cutoff, cutoff],
    ).fetchall()
    if not f_rows:
        warnings.append("unadjusted_prices_no_factor")
        return rows
    # Keep a single factor source to avoid mixing incompatible vendor conventions.
    primary_source = str(f_rows[-1][2])
    factors = [
        AdjustmentFactorVersion(
            instrument_id=instrument_id,
            trade_date=r[0],
            adj_factor=r[1],
            source=str(r[2]),
            source_asof=r[3].replace(tzinfo=UTC),
            ingested_at=r[4].replace(tzinfo=UTC),
            payload_hash=str(r[5]),
        )
        for r in f_rows
        if str(r[2]) == primary_source and r[0] <= end_d
    ]
    if not factors or all(f.trade_date < start_d for f in factors):
        warnings.append("unadjusted_prices_no_factor")
        return rows
    raw_ohlc = [(r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in rows]
    adj_ohlc = apply_forward_adjustment_asof(raw_ohlc, factors)
    return [
        (t_d, op, hi, lo, cl, orig[5], orig[6])
        for (t_d, op, hi, lo, cl), orig in zip(adj_ohlc, rows, strict=True)
    ]


def _period_return(series: list[TechnicalIndicatorPoint], sessions: int) -> float | None:
    if len(series) <= sessions or series[-(sessions + 1)].close <= 0:
        return None
    return round((series[-1].close / series[-(sessions + 1)].close - 1.0) * 100.0, 2)


def calculate_technical_analysis(
    connection: duckdb.DuckDBPyConnection,
    instrument_id: str,
    trade_date: date,
    *,
    asof: datetime,
    lookback_sessions: int = 120,
    benchmark_index_id: str | None = "000300.SH",
    source: str | None = None,
) -> TechnicalAnalysisSnapshot:
    """Compute deterministic indicators, signals, levels, and RS strictly as of ``asof``."""
    normalized_id = instrument_id.strip().upper()
    if not normalized_id:
        raise ValueError("instrument_id cannot be empty")
    if asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if not 20 <= lookback_sessions <= 250:
        raise ValueError("lookback_sessions must be between 20 and 250")
    normalized_source = source.strip() if source is not None and source.strip() else None
    normalized_benchmark = (
        benchmark_index_id.strip().upper()
        if benchmark_index_id is not None and benchmark_index_id.strip()
        else None
    )
    asof_utc = asof.astimezone(UTC)
    cutoff = asof_utc.replace(tzinfo=None)

    instrument_name, exchange = _load_instrument_meta(connection, normalized_id, cutoff)
    rows, ambiguous_keys, warnings = _load_daily_bars_pit(
        connection,
        instrument_id=normalized_id,
        trade_date=trade_date,
        cutoff=cutoff,
        lookback_sessions=lookback_sessions,
        source=normalized_source,
    )
    observed = len(rows)
    if observed == 0:
        rel_strength = RelativeStrengthSummary(
            benchmark_index_id=normalized_benchmark,
            available=False,
            aligned_sessions=0,
            rs_5d_pct=None,
            rs_20d_pct=None,
            rs_60d_pct=None,
            unavailable_reason="no_stock_bars",
        )
        return TechnicalAnalysisSnapshot(
            instrument_id=normalized_id,
            instrument_name=instrument_name,
            exchange=exchange,
            source=normalized_source,
            requested_trade_date=trade_date,
            latest_trade_date=None,
            asof=asof_utc,
            lookback_sessions=lookback_sessions,
            observed_bars=0,
            ambiguous_keys=ambiguous_keys,
            data_quality="no_data",
            latest=None,
            return_5d_pct=None,
            return_20d_pct=None,
            return_60d_pct=None,
            relative_strength=rel_strength,
            signals=(),
            support_levels=(),
            resistance_levels=(),
            series=(),
            warnings=tuple(warnings),
        )

    if observed < 20:
        data_quality = "insufficient_history"
        warnings.append("fewer_than_20_bars_available")
    elif observed < 60:
        data_quality = "partial_history"
        warnings.append("ma60_and_60d_return_require_at_least_60_bars")
    else:
        data_quality = "ready"

    rows = _apply_pit_adjustment_if_available(
        connection, normalized_id, rows, cutoff=cutoff, warnings=warnings
    )
    series = _compute_indicator_series(rows)
    signals = _detect_signals(series)
    supports, resistances = _extract_support_resistance(series)

    benchmark_closes: dict[date, float] = {}
    benchmark_reason: str | None = None
    if normalized_benchmark is not None:
        benchmark_closes, benchmark_reason = _load_benchmark_closes(
            connection,
            index_id=normalized_benchmark,
            trade_date=trade_date,
            cutoff=cutoff,
            lookback_sessions=lookback_sessions,
        )
    rel_strength = _compute_relative_strength(
        series, normalized_benchmark, benchmark_closes, benchmark_reason
    )

    return TechnicalAnalysisSnapshot(
        instrument_id=normalized_id,
        instrument_name=instrument_name,
        exchange=exchange,
        source=normalized_source,
        requested_trade_date=trade_date,
        latest_trade_date=series[-1].trade_date,
        asof=asof_utc,
        lookback_sessions=lookback_sessions,
        observed_bars=observed,
        ambiguous_keys=ambiguous_keys,
        data_quality=data_quality,
        latest=series[-1],
        return_5d_pct=_period_return(series, 5),
        return_20d_pct=_period_return(series, 20),
        return_60d_pct=_period_return(series, 60),
        relative_strength=rel_strength,
        signals=signals,
        support_levels=supports,
        resistance_levels=resistances,
        series=tuple(series),
        warnings=tuple(warnings),
    )
