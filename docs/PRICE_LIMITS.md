# A-share price-limit and board-count contract

## Rule data and point-in-time requirements

Do not hard-code today's board percentages as a universal lookup. The production rule
feed must carry exchange, board, security status, effective date range, availability
timestamp, source identifier, tick size, and initial no-limit listing sessions.
Historical changes are separate effective-dated records. Select only rules published
by the simulated decision timestamp.

Security board/status/listing-date snapshots are stored in the append-only
`instrument_classifications` table with effective dates and source availability timestamps.
The market-limit summary API joins only classifications and rules available at its requested
`asof` cutoff. Missing board/status, listing-session age, previous close, rule coverage,
or source timestamp yields UNKNOWN, never a guessed classification. Current security status
must not be applied retroactively.

## What daily OHLC can establish

- limit_up / limit_down: close equals the tick-rounded limit price.
- one_word_limit_up / one_word_limit_down: open, high, low and close all equal the limit.
- touched_up_unsealed / touched_down_unsealed: high/low reached the limit but close did
  not finish there.
- normal, no_limit, or unknown.

Daily bars cannot establish intraday seal/unseal cycle counts, queue depth, seal amount,
time-to-seal, or actual fillability. Those require licensed minute, tick, or order-book
data. Never label a daily OHLC touch as a confirmed intraday break count.

Consecutive limit-up counts use a complete exchange trading-session sequence, not
calendar days. Unknown/missing observations break certainty. The market-limit ladder API uses a bounded, configurable lookback (2–60 exchange sessions) and reports only known streak heights. If the lookback begins during an unresolved limit-up run, the streak remains unknown rather than being mislabeled as a first board. Promotion rate counts only names with a known prior one-board state and a known current-session state. Ladder coverage is limited to current-session bars with a unique point-in-time instrument classification; it is not a claim of full-market universe coverage.

## Official references informing the contract

- SSE 2026 Trading Rules: STAR shares generally have a 20% daily limit and specified
  no-limit cases, including the first five listing sessions:
  https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml
- CSRC/SSE registration-system explanation: main-board IPOs have no limit for the
  first five sessions; from session six, the main-board limit remains 10%:
  https://www.sse.com.cn/home/component/news/c/c_20230201_5715622.shtml
- SZSE investor handbook: main-board ordinary shares 10%, risk-warning shares 5%,
  ChiNext shares 20%, with specified no-limit sessions:
  https://investor.szse.cn/institute/bookshelf/manualseriesbook/P020230403389861343977.pdf

These references are examples, not a complete production rule feed. Verify current SSE,
SZSE and BSE rules and historical effective dates before automated classification,
including ST/*ST, delisting, relisting, IPO regime transitions and board exceptions.
