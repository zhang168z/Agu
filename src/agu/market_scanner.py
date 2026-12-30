"""Composable full-market research scanner reusing deterministic technical indicators."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import duckdb

from agu.adjustments import AdjustmentFactorVersion, apply_forward_adjustment_asof
from agu.technical_analysis import (
    _compute_indicator_series,
    _detect_signals,
    _load_benchmark_closes,
)

_DISCLAIMER = (
    "Multi-criteria technical scan computed from local point-in-time OHLCV bars; "
    "research shortlist only, not a trading signal or return forecast."
)

ALLOWED_SCAN_SORT_KEYS = frozenset(
    {
        "score",
        "return_5d_pct",
        "return_20d_pct",
        "rs_20d_pct",
        "volume_ratio_20",
        "rsi14",
        "change_pct",
        "atr14_pct",
    }
)

SCAN_PRESETS: dict[str, dict[str, object]] = {
    "trend_momentum": {
        "required_signals": ("ma_bullish_alignment",),
        "min_return_20d_pct": 0.0,
    },
    "breakout_20d": {
        "required_signals": ("breakout_20d_high",),
    },
    "pullback_ma20": {
        "required_signals": ("uptrend_pullback_ma20",),
    },
    "volume_surge": {
        "required_signals": ("volume_surge_up",),
    },
    "macd_kdj_cross": {
        "any_signals": ("macd_golden_cross", "kdj_oversold_golden_cross"),
    },
    "oversold_rebound": {
        "max_rsi14": 35.0,
    },
}


@dataclass(frozen=True, slots=True)
class MarketScanRequest:
    trade_date: date
    asof: datetime
    source: str | None = None
    lookback_sessions: int = 120
    benchmark_index_id: str | None = "000300.SH"
    preset: str | None = None
    exchanges: tuple[str, ...] | None = None
    min_close: float | None = None
    max_close: float | None = None
    min_change_pct: float | None = None
    max_change_pct: float | None = None
    min_return_5d_pct: float | None = None
    max_return_5d_pct: float | None = None
    min_return_20d_pct: float | None = None
    max_return_20d_pct: float | None = None
    min_rsi14: float | None = None
    max_rsi14: float | None = None
    min_volume_ratio_20: float | None = None
    max_volume_ratio_20: float | None = None
    min_atr14_pct: float | None = None
    max_atr14_pct: float | None = None
    min_rs_20d_pct: float | None = None
    min_avg_turnover_20: float | None = None
    required_signals: tuple[str, ...] = ()
    any_signals: tuple[str, ...] = ()
    exclude_st: bool = True
    min_bars: int = 20
    sort_by: str = "score"
    limit: int = 50


@dataclass(frozen=True, slots=True)
class MarketScanCandidate:
    instrument_id: str
    name: str
    exchange: str
    trade_date: date
    close: float
    change_pct: float | None
    observed_bars: int
    return_5d_pct: float | None
    return_20d_pct: float | None
    rs_20d_pct: float | None
    ma20: float | None
    ma60: float | None
    rsi14: float | None
    macd_dif: float | None
    kdj_k: float | None
    volume_ratio_20: float | None
    atr14_pct: float | None
    score: int
    signals: tuple[str, ...]
    signal_codes: tuple[str, ...]
    risk_flags: tuple[str, ...]
    avg_turnover_20: float | None = None


@dataclass(frozen=True, slots=True)
class MarketScanResult:
    trade_date: date
    asof: datetime
    preset: str | None
    benchmark_index_id: str | None
    total_scanned: int
    eligible_count: int
    matched_count: int
    excluded_st_count: int
    insufficient_history_count: int
    ambiguous_keys: int
    items: tuple[MarketScanCandidate, ...]
    warnings: tuple[str, ...]
    disclaimer: str = _DISCLAIMER


def _is_st_name(name: str) -> bool:
    upper = name.upper()
    return upper.startswith("ST") or upper.startswith("*ST") or "退市" in name


def _in_range(value: float | None, low: float | None, high: float | None) -> bool:
    if low is None and high is None:
        return True
    if value is None:
        return False
    if low is not None and value < low:
        return False
    if high is not None and value > high:
        return False
    return True


def _compute_score(latest, ret_5d: float | None, ret_20d: float | None, signals) -> int:
    score = 0
    if latest.ma20 is not None and latest.close > latest.ma20:
        score += 1
        if latest.ma60 is not None and latest.ma20 > latest.ma60:
            score += 1
    elif latest.ma20 is not None and latest.close < latest.ma20:
        score -= 1

    if ret_20d is not None:
        if ret_20d >= 5.0:
            score += 2
        elif ret_20d > 0.0:
            score += 1
        elif ret_20d < -5.0:
            score -= 1

    if ret_5d is not None:
        if ret_5d > 0.0:
            score += 1
        elif ret_5d < 0.0:
            score -= 1

    if latest.volume_ratio_20 is not None:
        if latest.volume_ratio_20 >= 1.5 and (latest.change_pct or 0.0) > 0.0:
            score += 1
        elif latest.volume_ratio_20 < 0.65:
            score -= 1

    if latest.rsi14 is not None:
        if 50.0 <= latest.rsi14 <= 70.0:
            score += 1
        elif latest.rsi14 > 80.0:
            score -= 1

    for sig in signals:
        if sig.direction == "bullish":
            score += 1
        elif sig.direction == "bearish":
            score -= 1
    return score


def _load_master_names(
    connection: duckdb.DuckDBPyConnection,
    cutoff: datetime,
) -> dict[str, tuple[str, str]]:
    has_versioned = int(
        connection.execute("SELECT COUNT(*) FROM instrument_master_versions").fetchone()[0]
    ) > 0
    if has_versioned:
        rows = connection.execute(
            """
            WITH eligible AS (
                SELECT instrument_id, name, exchange, source_asof, ingested_at, payload_hash
                FROM instrument_master_versions
                WHERE source_asof <= ? AND ingested_at <= ?
            ),
            ranked AS (
                SELECT instrument_id, name, exchange,
                       COUNT(DISTINCT payload_hash) OVER (
                           PARTITION BY instrument_id, source_asof
                       ) AS variants,
                       ROW_NUMBER() OVER (
                           PARTITION BY instrument_id
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM eligible
            )
            SELECT instrument_id, name, exchange FROM ranked WHERE rn = 1 AND variants = 1
            """,
            [cutoff, cutoff],
        ).fetchall()
        return {str(r[0]): (str(r[1]), str(r[2])) for r in rows}

    rows = connection.execute(
        "SELECT instrument_id, name, exchange FROM instrument_master"
    ).fetchall()
    return {str(r[0]): (str(r[1]), str(r[2])) for r in rows}


_SCAN_SNAPSHOT_CACHE: dict[tuple, dict] = {}
_SCAN_CACHE_LOCK = threading.Lock()


def _db_identity(connection: duckdb.DuckDBPyConnection) -> str:
    try:
        rows = connection.execute("PRAGMA database_list").fetchall()
        for r in rows:
            if len(r) >= 3 and r[2]:
                return str(r[2])
    except Exception:  # noqa: BLE001
        pass
    return ":memory:"


def _load_scan_bars(
    connection: duckdb.DuckDBPyConnection,
    *,
    trade_date: date,
    cutoff: datetime,
    lookback_sessions: int,
    source: str | None,
) -> tuple[dict[str, list[tuple]], int, list[str]]:
    warnings: list[str] = []
    source_filter = " AND source = ?" if source is not None else ""
    source_params: list[object] = [source] if source is not None else []
    # Bound the scan window to avoid reading full multi-year history from 5M+ version rows.
    lookback_start = trade_date - timedelta(days=int(lookback_sessions * 2.2) + 45)

    version_count = int(
        connection.execute(
            f"SELECT COUNT(*) FROM daily_bar_versions "
            f"WHERE trade_date BETWEEN ? AND ?{source_filter}",
            [lookback_start, trade_date, *source_params],
        ).fetchone()[0]
    )
    if version_count > 0:
        rows = connection.execute(
            f"""
            WITH eligible AS (
                SELECT instrument_id, trade_date, open, high, low, close, volume, turnover,
                       source_asof, payload_hash
                FROM daily_bar_versions
                WHERE trade_date BETWEEN ? AND ?
                  AND source_asof <= ?
                  AND ingested_at <= ?{source_filter}
            ),
            per_key AS (
                SELECT
                    instrument_id,
                    trade_date,
                    open,
                    high,
                    low,
                    close,
                    volume,
                    turnover,
                    source_asof,
                    payload_hash,
                    MAX(source_asof) OVER (
                        PARTITION BY instrument_id, trade_date
                    ) AS latest_asof
                FROM eligible
            ),
            latest_only AS (
                SELECT
                    instrument_id,
                    trade_date,
                    open,
                    high,
                    low,
                    close,
                    volume,
                    turnover,
                    COUNT(DISTINCT payload_hash) OVER (
                        PARTITION BY instrument_id, trade_date
                    ) AS variant_cnt,
                    ROW_NUMBER() OVER (
                        PARTITION BY instrument_id, trade_date
                        ORDER BY payload_hash
                    ) AS key_rn
                FROM per_key
                WHERE source_asof = latest_asof
            ),
            ranked_bars AS (
                SELECT
                    instrument_id,
                    trade_date,
                    open,
                    high,
                    low,
                    close,
                    volume,
                    turnover,
                    variant_cnt,
                    ROW_NUMBER() OVER (
                        PARTITION BY instrument_id ORDER BY trade_date DESC
                    ) AS rn
                FROM latest_only
                WHERE key_rn = 1
            )
            SELECT instrument_id, trade_date, open, high, low, close, volume, turnover, variant_cnt
            FROM ranked_bars
            WHERE rn <= ? OR variant_cnt > 1
            ORDER BY instrument_id, trade_date ASC
            """,
            [lookback_start, trade_date, cutoff, cutoff, *source_params, lookback_sessions],
        ).fetchall()
        grouped: dict[str, list[tuple]] = {}
        ambiguous_keys = 0
        for row in rows:
            if int(row[8]) > 1:
                ambiguous_keys += 1
                continue
            grouped.setdefault(str(row[0]), []).append(row[1:8])
        if ambiguous_keys > 0:
            warnings.append(f"ambiguous_daily_bar_versions_excluded:{ambiguous_keys}")
        return grouped, ambiguous_keys, warnings

    warnings.append("canonical_daily_bars_fallback_used")
    ambiguous_keys = 0
    rows = connection.execute(
        f"""
        WITH ranked_bars AS (
            SELECT instrument_id, trade_date, open, high, low, close, volume, turnover,
                   ROW_NUMBER() OVER (
                       PARTITION BY instrument_id ORDER BY trade_date DESC
                   ) AS rn
            FROM daily_bars
            WHERE trade_date BETWEEN ? AND ?
              AND source_asof IS NOT NULL
              AND source_asof <= ?{source_filter}
        )
        SELECT instrument_id, trade_date, open, high, low, close, volume, turnover
        FROM ranked_bars
        WHERE rn <= ?
        ORDER BY instrument_id, trade_date ASC
        """,
        [lookback_start, trade_date, cutoff, *source_params, lookback_sessions],
    ).fetchall()

    grouped = {}
    for row in rows:
        grouped.setdefault(str(row[0]), []).append(row[1:])
    return grouped, ambiguous_keys, warnings


def _build_scan_snapshot(
    connection: duckdb.DuckDBPyConnection,
    *,
    trade_date: date,
    cutoff: datetime,
    lookback_sessions: int,
    source: str | None,
    bench_id: str | None,
) -> dict:
    names = _load_master_names(connection, cutoff)
    grouped, ambiguous_keys, warnings = _load_scan_bars(
        connection,
        trade_date=trade_date,
        cutoff=cutoff,
        lookback_sessions=lookback_sessions,
        source=source,
    )

    benchmark_closes: dict[date, float] = {}
    if bench_id is not None:
        benchmark_closes, bench_reason = _load_benchmark_closes(
            connection,
            index_id=bench_id,
            trade_date=trade_date,
            cutoff=cutoff,
            lookback_sessions=lookback_sessions,
        )
        if bench_reason is not None:
            warnings.append(bench_reason)

    factors_by_inst: dict[str, list[AdjustmentFactorVersion]] = {}
    has_factor_table = int(
        connection.execute(
            """
            SELECT COUNT(*) FROM information_schema.tables
            WHERE table_schema = 'main' AND table_name = 'adjustment_factor_versions'
            """
        ).fetchone()[0]
    )
    if has_factor_table and grouped:
        f_rows = connection.execute(
            """
            WITH eligible AS (
                SELECT instrument_id, trade_date, adj_factor, source,
                       source_asof, ingested_at, payload_hash,
                       ROW_NUMBER() OVER (
                           PARTITION BY instrument_id, trade_date
                           ORDER BY source_asof DESC, ingested_at DESC, payload_hash
                       ) AS rn
                FROM adjustment_factor_versions
                WHERE trade_date <= ?
                  AND source_asof <= ?
                  AND ingested_at <= ?
            )
            SELECT instrument_id, trade_date, adj_factor, source,
                   source_asof, ingested_at, payload_hash
            FROM eligible
            WHERE rn = 1
            ORDER BY instrument_id, trade_date
            """,
            [trade_date, cutoff, cutoff],
        ).fetchall()
        for r in f_rows:
            factors_by_inst.setdefault(str(r[0]), []).append(
                AdjustmentFactorVersion(
                    instrument_id=str(r[0]),
                    trade_date=r[1],
                    adj_factor=r[2],
                    source=str(r[3]),
                    source_asof=r[4].replace(tzinfo=UTC),
                    ingested_at=r[5].replace(tzinfo=UTC),
                    payload_hash=str(r[6]),
                )
            )
    if not factors_by_inst:
        warnings.append("unadjusted_prices_no_factor")

    records: list[tuple[MarketScanCandidate, bool, frozenset[str]]] = []
    for inst_id, bar_rows in grouped.items():
        name, exchange = names.get(inst_id, (inst_id, inst_id.rsplit(".", 1)[-1]))
        is_st = _is_st_name(name)
        inst_factors = factors_by_inst.get(inst_id)
        if inst_factors:
            primary_source = inst_factors[-1].source
            same_source = [f for f in inst_factors if f.source == primary_source]
            raw_ohlc = [
                (r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4])) for r in bar_rows
            ]
            adj_ohlc = apply_forward_adjustment_asof(raw_ohlc, same_source)
            bar_rows = [
                (t_d, op, hi, lo, cl, orig[5], orig[6])
                for (t_d, op, hi, lo, cl), orig in zip(adj_ohlc, bar_rows, strict=True)
            ]
        series = _compute_indicator_series(bar_rows)
        latest = series[-1]
        signals = _detect_signals(series)
        signal_codes = tuple(sig.code for sig in signals)
        signal_names = tuple(sig.name for sig in signals)
        signal_code_set = frozenset(signal_codes)

        ret_5d = (
            round((series[-1].close / series[-6].close - 1.0) * 100.0, 2)
            if len(series) >= 6 and series[-6].close > 0
            else None
        )
        ret_20d = (
            round((series[-1].close / series[-21].close - 1.0) * 100.0, 2)
            if len(series) >= 21 and series[-21].close > 0
            else None
        )
        rs_20d: float | None = None
        if benchmark_closes:
            aligned = [
                (pt.close, benchmark_closes[pt.trade_date])
                for pt in series
                if pt.trade_date in benchmark_closes and benchmark_closes[pt.trade_date] > 0
            ]
            if len(aligned) >= 21:
                s_ret = (aligned[-1][0] / aligned[-21][0] - 1.0) * 100.0
                b_ret = (aligned[-1][1] / aligned[-21][1] - 1.0) * 100.0
                rs_20d = round(s_ret - b_ret, 2)

        recent_turnovers = [
            float(pt.turnover)
            for pt in series[-20:]
            if pt.turnover is not None and pt.turnover >= 0
        ]
        avg_turnover_20 = (
            round(sum(recent_turnovers) / len(recent_turnovers), 2)
            if recent_turnovers
            else None
        )

        risk_flags: list[str] = []
        if is_st:
            risk_flags.append("special_treatment_name")
        if latest.rsi14 is not None and latest.rsi14 >= 75.0:
            risk_flags.append("rsi_overbought")
        if latest.atr14_pct is not None and latest.atr14_pct >= 8.0:
            risk_flags.append("high_volatility_atr14")
        if avg_turnover_20 is not None and avg_turnover_20 < 30_000_000.0:
            risk_flags.append("low_liquidity_20d")
        if latest.change_pct is not None and latest.change_pct >= 9.5:
            risk_flags.append("limit_up_chase")
        if latest.trade_date.month in {1, 4, 8, 10}:
            risk_flags.append("earnings_window")

        score = _compute_score(latest, ret_5d, ret_20d, signals)
        cand = MarketScanCandidate(
            instrument_id=inst_id,
            name=name,
            exchange=exchange,
            trade_date=latest.trade_date,
            close=latest.close,
            change_pct=latest.change_pct,
            observed_bars=len(series),
            return_5d_pct=ret_5d,
            return_20d_pct=ret_20d,
            rs_20d_pct=rs_20d,
            ma20=latest.ma20,
            ma60=latest.ma60,
            rsi14=latest.rsi14,
            macd_dif=latest.macd_dif,
            kdj_k=latest.kdj_k,
            volume_ratio_20=latest.volume_ratio_20,
            atr14_pct=latest.atr14_pct,
            avg_turnover_20=avg_turnover_20,
            score=score,
            signals=signal_names,
            signal_codes=signal_codes,
            risk_flags=tuple(risk_flags),
        )
        records.append((cand, is_st, signal_code_set))

    return {
        "total_scanned": len(grouped),
        "ambiguous_keys": ambiguous_keys,
        "warnings": tuple(warnings),
        "records": records,
    }


def run_market_scan(
    connection: duckdb.DuckDBPyConnection,
    request: MarketScanRequest,
) -> MarketScanResult:
    """Run a composable point-in-time market scan across all locally available stocks."""
    if request.asof.tzinfo is None:
        raise ValueError("asof must be timezone-aware")
    if not 20 <= request.lookback_sessions <= 250:
        raise ValueError("lookback_sessions must be between 20 and 250")
    if not 1 <= request.limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if not 1 <= request.min_bars <= 250:
        raise ValueError("min_bars must be between 1 and 250")
    if request.sort_by not in ALLOWED_SCAN_SORT_KEYS:
        allowed = ", ".join(sorted(ALLOWED_SCAN_SORT_KEYS))
        raise ValueError(f"sort_by must be one of: {allowed}")

    preset_name = request.preset.strip() if request.preset and request.preset.strip() else None
    preset_cfg: dict[str, object] = {}
    if preset_name is not None:
        if preset_name not in SCAN_PRESETS:
            allowed = ", ".join(sorted(SCAN_PRESETS))
            raise ValueError(f"preset must be one of: {allowed}")
        preset_cfg = SCAN_PRESETS[preset_name]

    required_signals = tuple(
        dict.fromkeys(
            [
                *preset_cfg.get("required_signals", ()),
                *(s.strip() for s in request.required_signals if s.strip()),
            ]
        )
    )
    any_signals = tuple(
        dict.fromkeys(
            [
                *preset_cfg.get("any_signals", ()),
                *(s.strip() for s in request.any_signals if s.strip()),
            ]
        )
    )
    min_ret_20d = (
        request.min_return_20d_pct
        if request.min_return_20d_pct is not None
        else preset_cfg.get("min_return_20d_pct")
    )
    max_rsi = request.max_rsi14 if request.max_rsi14 is not None else preset_cfg.get("max_rsi14")

    allowed_exchanges = (
        {ex.strip().upper() for ex in request.exchanges if ex.strip()}
        if request.exchanges is not None
        else None
    )
    if request.exchanges is not None and not allowed_exchanges:
        raise ValueError("exchanges must contain at least one exchange")

    source = request.source.strip() if request.source and request.source.strip() else None
    bench_id = (
        request.benchmark_index_id.strip().upper()
        if request.benchmark_index_id and request.benchmark_index_id.strip()
        else None
    )
    asof_utc = request.asof.astimezone(UTC)
    cutoff = asof_utc.replace(tzinfo=None)

    snap_cnt, snap_max = connection.execute(
        "SELECT COUNT(*), MAX(source_asof) FROM daily_bars WHERE trade_date = ?",
        [request.trade_date],
    ).fetchone()
    db_id = _db_identity(connection)
    snap_max_str = "" if snap_max is None else str(snap_max)
    effective_cutoff_key = (
        "latest" if (snap_max is None or cutoff >= snap_max) else asof_utc.isoformat()
    )
    cache_key = (
        db_id,
        request.trade_date.isoformat(),
        source or "",
        request.lookback_sessions,
        bench_id or "",
        effective_cutoff_key,
        int(snap_cnt),
        snap_max_str,
    )
    snapshot = None
    if db_id != ":memory:":
        with _SCAN_CACHE_LOCK:
            snapshot = _SCAN_SNAPSHOT_CACHE.get(cache_key)
    if snapshot is None:
        snapshot = _build_scan_snapshot(
            connection,
            trade_date=request.trade_date,
            cutoff=cutoff,
            lookback_sessions=request.lookback_sessions,
            source=source,
            bench_id=bench_id,
        )
        if db_id != ":memory:":
            with _SCAN_CACHE_LOCK:
                if len(_SCAN_SNAPSHOT_CACHE) >= 4:
                    _SCAN_SNAPSHOT_CACHE.clear()
                _SCAN_SNAPSHOT_CACHE[cache_key] = snapshot

    total_scanned = snapshot["total_scanned"]
    ambiguous_keys = snapshot["ambiguous_keys"]
    warnings = snapshot["warnings"]
    eligible_count = 0
    excluded_st_count = 0
    insufficient_history_count = 0
    matched: list[MarketScanCandidate] = []

    for cand, is_st, signal_code_set in snapshot["records"]:
        if allowed_exchanges is not None and cand.exchange.upper() not in allowed_exchanges:
            continue
        if request.exclude_st and is_st:
            excluded_st_count += 1
            continue
        if cand.observed_bars < request.min_bars:
            insufficient_history_count += 1
            continue

        eligible_count += 1
        if not _in_range(cand.close, request.min_close, request.max_close):
            continue
        if not _in_range(cand.change_pct, request.min_change_pct, request.max_change_pct):
            continue
        if not _in_range(cand.return_5d_pct, request.min_return_5d_pct, request.max_return_5d_pct):
            continue
        if not _in_range(cand.return_20d_pct, min_ret_20d, request.max_return_20d_pct):
            continue
        if not _in_range(cand.rsi14, request.min_rsi14, max_rsi):
            continue
        if not _in_range(
            cand.volume_ratio_20, request.min_volume_ratio_20, request.max_volume_ratio_20
        ):
            continue
        if not _in_range(cand.atr14_pct, request.min_atr14_pct, request.max_atr14_pct):
            continue
        if request.min_rs_20d_pct is not None and (
            cand.rs_20d_pct is None or cand.rs_20d_pct < request.min_rs_20d_pct
        ):
            continue
        if request.min_avg_turnover_20 is not None and (
            cand.avg_turnover_20 is None or cand.avg_turnover_20 < request.min_avg_turnover_20
        ):
            continue
        if required_signals and not all(code in signal_code_set for code in required_signals):
            continue
        if any_signals and not any(code in signal_code_set for code in any_signals):
            continue
        matched.append(cand)

    matched.sort(
        key=lambda item: (
            getattr(item, request.sort_by) is None,
            -(
                float(getattr(item, request.sort_by))
                if getattr(item, request.sort_by) is not None
                else 0.0
            ),
            item.instrument_id,
        )
    )
    return MarketScanResult(
        trade_date=request.trade_date,
        asof=asof_utc,
        preset=preset_name,
        benchmark_index_id=bench_id,
        total_scanned=total_scanned,
        eligible_count=eligible_count,
        matched_count=len(matched),
        excluded_st_count=excluded_st_count,
        insufficient_history_count=insufficient_history_count,
        ambiguous_keys=ambiguous_keys,
        items=tuple(matched[: request.limit]),
        warnings=tuple(warnings),
    )
