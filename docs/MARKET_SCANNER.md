# Multi-Criteria Market Scanner

Phase 3.3 adds `src/agu/market_scanner.py` (`POST /api/v1/market-data/screening/scan`)
and removes the large `UNNEST(?)` instrument-list bottleneck from
`src/agu/technical_screen.py`.

## Endpoint

```http
POST /api/v1/market-data/screening/scan
Content-Type: application/json

{
  "trade_date": "2026-12-25",
  "asof": "2026-12-27T23:59:00+08:00",
  "preset": "trend_momentum",
  "exchanges": ["SH", "SZ"],
  "exclude_st": true,
  "sort_by": "score",
  "limit": 50
}
```

## Built-in Presets

- `trend_momentum`: requires `ma_bullish_alignment` and `return_20d_pct >= 0`.
- `breakout_20d`: requires `breakout_20d_high`.
- `pullback_ma20`: requires `uptrend_pullback_ma20`.
- `volume_surge`: requires `volume_surge_up`.
- `macd_kdj_cross`: matches either `macd_golden_cross` or `kdj_oversold_golden_cross`.
- `oversold_rebound`: filters `rsi14 <= 35`.

## Safety & Point-in-Time Guarantees

- All OHLCV bars and master records respect `trade_date <= requested`,
  `source_asof <= asof`, and `ingested_at <= asof`.
- Same-timestamp conflicting `payload_hash` rows in `daily_bar_versions` are
  excluded and counted in `ambiguous_keys`.
- Results are research shortlists only, not investment advice or execution signals.
