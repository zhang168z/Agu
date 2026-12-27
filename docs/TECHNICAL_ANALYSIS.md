# Technical Analysis & Deterministic Pattern Engine

`src/agu/technical_analysis.py` computes point-in-time technical indicators,
deterministic chart-pattern labels, support/resistance levels, and relative
strength against a benchmark index using locally stored OHLCV bars.

## API Endpoint

```http
GET /api/v1/market-data/technical/analysis
  ?instrument_id=600519.SH
  &trade_date=2026-12-25
  &asof=2026-12-27T23:59:00+08:00
  &lookback_sessions=120
  &benchmark_index_id=000300.SH
  &source=fqgate
```

- `asof` must include a timezone offset (`422` otherwise).
- `lookback_sessions` must be between `20` and `250`.
- `source` is optional; when omitted, all sources are eligible and the latest
  `source_asof` version per `trade_date` is selected.
- Same-timestamp conflicting `payload_hash` rows in `daily_bar_versions` are
  excluded and counted in `ambiguous_keys`.
- If `daily_bar_versions` has zero rows for the requested instrument, the
  engine falls back to canonical `daily_bars` (with `source_asof <= asof`) and
  records `"canonical_daily_bars_fallback_used"` in `warnings`.

## Indicators

Warmup bars are returned as `null` (never zero-filled):

- **Moving Averages**: `MA5`, `MA10`, `MA20`, `MA60`
- **MACD(12, 26, 9)**: `EMA12 - EMA26`, `DEA = EMA9(DIF)`, `hist = 2 * (DIF - DEA)`
- **RSI(14)**: Wilder smoothing initialized over the first 14 price changes
- **KDJ(9, 3, 3)**: 9-bar RSV with initial `K = D = 50`, `J = 3K - 2D`
- **Bollinger Bands(20, 2)**: `MA20 ± 2σ` (population stddev) and bandwidth %
- **ATR(14)**: 14-bar average true range and `ATR14 / close * 100`
- **Volume**: `vol_ma5`, `vol_ma20`, and `volume_ratio_20` (current volume / prior 20-bar mean)

## Deterministic Pattern Labels

Signals are emitted strictly from observable indicator/OHLCV rules with exact
numerical `evidence`:

- Trend: `ma_bullish_alignment`, `ma_bearish_alignment`, `ma_convergence`
- Breakout / Pullback: `breakout_20d_high`, `breakdown_20d_low`,
  `uptrend_pullback_ma20`, `bollinger_squeeze`, `bollinger_upper_breakout`,
  `bollinger_lower_breakout`
- Volume-Price: `volume_surge_up`, `volume_surge_down`, `volume_dry_up`
- Oscillators: `macd_golden_cross`, `macd_death_cross`,
  `kdj_oversold_golden_cross`, `kdj_overbought_death_cross`,
  `rsi_overbought`, `rsi_oversold`
- Candlestick: `bullish_engulfing`, `bearish_engulfing`, `long_lower_shadow`,
  `gap_up`, `gap_down`

## Scope & Limitations

- Results are descriptive research aids, not trading signals or return forecasts.
- When `benchmark_index_id` is supplied, relative strength (`RS 5d/20d/60d`) is
  computed strictly on exact matching `trade_date` intersections with no
  imputation for missing dates.
- Support/resistance levels combine confirmed 5-bar pivots (recent 60 bars),
  `MA20`/`MA60`, and prior 20-bar high/low, deduplicated within `1.0%` and
  capped at 3 levels per side.
