# Local chart-pattern similarity v1

For a chart sample that has an instrument identifier, trade date, and daily timeframe,
the local app can retrieve historical OHLCV windows with a similar shape.

    GET /api/v1/patterns/samples/{sample_id}/similar?asof=...&lookback_sessions=120&limit=20

The matcher:
- Uses 21 consecutive exchange sessions to build 20 daily feature observations.
- Compares close-to-close return, candle body, intraday range, close position in range,
  and volume relative to the window median.
- Scales each feature family before calculating weighted RMS distance. Similarity is
  100 * exp(-distance) and is a ranking measure, not a probability.
- Uses only rows with a non-null source timestamp no later than the requested cutoff.
- Requires consecutive exchange sessions; gaps break a candidate window.
- Streams the query in batches and retains only a small top-match set. Memory is bounded
  by one instrument's requested history plus the retained matches.
- Excludes windows from the same instrument that overlap the labelled sample window.

Limitations:
- Uploaded pixels are not interpreted. The matcher uses locally stored market bars for
  the sample's linked instrument and date; images without those fields remain a manual
  preference library.
- The candidate universe is the current instrument master. It is not a historical
  point-in-time universe.
- daily_bars holds the latest canonical row per instrument/session. Later imports may
  overwrite earlier source revisions; this endpoint cannot reconstruct those revisions.
- This first version reports shape similarity only. It does not calculate forward
  returns, estimate win rates, or train a personal preference model.
- Similarity is research retrieval, not a buy/sell signal.

A later version must add immutable source-version history, a survivorship-controlled
universe, and forward 5/10/20/60-session outcome statistics before performance claims.