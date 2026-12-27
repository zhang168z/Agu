# AI Multi-Agent Research System

Phase 4 introduces `src/agu/research_agents.py` and
`POST /api/v1/research/reports/generate`.

## Architecture

- **Program calculates, agents interpret, auditor verifies**:
  1. `market_analyst`: interprets broad-market index regime, style divergence,
     and 20-session sentiment trend.
  2. `technical_analyst`: interprets deterministic OHLCV indicators, signals,
     and support/resistance levels.
  3. `relative_strength_analyst`: evaluates aligned `RS 5d/20d` vs benchmark.
  4. `fundamental_analyst`: interprets point-in-time TTM financial snapshots
     when `fundamental_source` is provided; otherwise explicitly returns
     `insufficient_data` without fabricating figures.
  5. **Bull / Bear Debate**: collects bullish vs bearish evidence points and
     computes a transparent balance assessment.
  6. **Risk Officer**: flags volatility (`ATR14%`), overbought `RSI14`,
     bearish market regime, `ambiguous_keys`, partial history, fundamental
     quality flags, and ST naming.
  7. **Evidence Auditor**: guarantees every cited `evidence_id` exists in the
     attached `evidence` table (`dangling_citations == []`).
- **Output**: structured JSON plus ready-to-download Chinese Markdown report.

## API

```http
POST /api/v1/research/reports/generate
Content-Type: application/json

{
  "instrument_id": "600519.SH",
  "trade_date": "2026-12-25",
  "asof": "2026-12-27T23:59:00+08:00",
  "benchmark_index_id": "000300.SH"
}
```
