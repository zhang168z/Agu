# Personal Pattern Preference Learning

Phase 5 adds `src/agu/pattern_learning.py` and
`GET /api/v1/patterns/preference-scan` to turn user-labelled chart samples
(`preferred` vs `rejected`) into a reusable market-wide similarity scan.

## Endpoint

```http
GET /api/v1/patterns/preference-scan
  ?trade_date=2026-12-25
  &asof=2026-12-27T23:59:00+08:00
  &limit=20
  &min_preferred_similarity_pct=0
```

## Scoring

- For each usable `preferred` / `rejected` sample linked to 21 consecutive
  point-in-time daily OHLCV bars, a 20-session normalized signature is built
  via `agu.pattern_matching._window_signature`.
- Each stock's latest 20-session shape is scored against all usable preferred
  and rejected signatures:
  `preference_score = max_preferred_similarity_pct - max_rejected_similarity_pct`
  (`0` penalty when no usable rejected samples exist).
- Image-only or incomplete samples are counted in `unusable_sample_ids` and
  never fabricated.
