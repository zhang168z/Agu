# Local chart samples and feedback

Chart samples are stored only under the configured AGU_DATA_DIR in the chart_samples
subdirectory. The database stores metadata and a relative path; image bytes are never
sent to an LLM or third-party service by these endpoints.

## API

- POST /api/v1/patterns/samples — upload PNG, JPEG, or WebP (maximum 10 MB), with
  optional instrument/date, timeframe, label, notes, and JSON string-array tags.
- GET /api/v1/patterns/samples — list samples, optionally filtered by label or instrument.
- GET /api/v1/patterns/samples/{sample_id}/image — retrieve the local image.
- PATCH /api/v1/patterns/samples/{sample_id} — update the user's label and/or notes.

Labels are preferred, rejected, and neutral. Timeframes are daily, weekly, monthly,
and intraday. The API derives file type from the file signature, generates its own
filename, streams uploads in 1 MB chunks, and enforces a 10 MB limit. Original filenames
are metadata only and are never used as filesystem paths.

This is the storage and feedback foundation only. It does not yet infer chart content,
extract candlestick features from screenshots, call an external vision model, or claim
to learn a trading preference model. Similarity and 5/10/20/60-session outcome analysis
remain separate milestones.
