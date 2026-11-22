# Change report

## Original notebook: issues found and corrected (original file untouched)
| # | Original | Problem | Fix |
|---|---|---|---|
| 1 | `pd.read_csv(".\\stock.csv")` | Windows-only path; `Date` kept as text | Configurable path; dates parsed; falls back to acquired data |
| 2 | `stock_df.sort_values(...)` | Result discarded (not sorted) | Sort assigned |
| 3 | AMZN daily-return loop used `df[j-1]` | `j` was a stale variable from the previous cell: every return divided by the same wrong price | Correct `df[i-1]`; loop cross-checked against `pct_change` with an assertion |
| 4 | `daily_return()` `fillna(0)` | Inserts fake zero-return days; biases mean/std/correlation; hides gaps | NaN kept (`fill_first=True` reproduces old display) |
| 5 | `normalize()` used `x[i][0]` | Label lookup of key 0; breaks on non-default index or leading NaN | Rebased at first valid observation |
| 6 | "Average return of S&P500" answered with price mean | Wrong metric | Computed from returns (daily, annualised, CAGR); coefficient of variation added next to dollar std |
| 7 | Mini-challenge answers hand-typed in a code cell; "BA deals with hotels" | Unverifiable; BA is Boeing (aerospace) | Original text preserved with a reviewer correction; answers now computed |
| 8 | Normalised interactive chart titled "Prices" | Mislabel | Fixed; axis titles added to all charts |
| 9 | `ff.create_distplot` | Removed in plotly >= 6 | Used when available, KDE fallback otherwise; NaN removed first |
| 10 | Unused `copy` import, empty cell, no heatmap bounds | Clutter | Removed / `vmin=-1, vmax=1` |
Original cells, comments, mini-challenges, plots and explanations are retained in order.

## Added (sections 2A-2D and 9-23)
Configuration cell; modular acquisition (Yahoo -> Stooq prices, FRED macro, SEC EDGAR fundamentals/filings, third-party headlines/extras); raw/processed storage with timestamped never-overwritten snapshots, manifest, TTL cache, validated merge, revision log; Data Freshness Monitor; Data Quality Report; OHLCV analysis; returns/performance; risk (vol, downside vol, drawdown, VaR/CVaR); trend/rolling; benchmark; correlation; **Institutional Activity & Volume Research** (RVOL, price-volume table, OBV, A/D, CMF, anomaly summary); fundamentals with derived quarters and filing metadata; valuation multiples, historical P/E, peer table, DCF with scenarios and sensitivity; macro context; news/events with verified/unverified status; CFD checklist; append-only journal with forward evaluation; consolidated dashboard; timestamped report export.

## Design decisions worth knowing
- RVOL baseline excludes the current bar. A/D: zero-range candles contribute 0 flow and are counted. Returns use Adj Close when supplied, else Close (stated per symbol).
- Missing data is NaN/"unavailable", never zero; the only exception (net debt in the DCF when one component is untagged) is flagged in the output.
- Two things in `prices`/`events` are heuristics: keyword news categories and Stooq's ticker mapping.

## Verification actually performed (see below for what was NOT)
- 26 unit tests pass (returns, drawdown, RVOL, OBV/A-D/CMF incl. zero-range, storage no-overwrite, cache, merge/revisions, provider fallback, stale-cache labelling, total-failure handling, per-series macro failure, missing SEC credentials, Q4/YTD derivation, TTM contiguity, DCF closed form, quality flags, journal append-only).
- Notebook JSON valid; executed start-to-finish in **synthetic-fixture mode**: 0 errors, 13 static + 24 interactive charts rendered, dashboard populated.
- Executed start-to-finish in **live mode with no network**: 0 errors, every source shown as failed in the freshness table, 53 dependent cells printed SKIPPED, dashboard shows "unavailable" (nothing fabricated).

## NOT verified (be aware)
- **No live source was reachable from the build sandbox** (Yahoo, Stooq, FRED, SEC all blocked). The Yahoo/Stooq/FRED/SEC request code, `yfinance` news/holder/analyst schemas, and real XBRL tag coverage for your tickers are untested against live responses. Expect to adjust small things on first live run (e.g. a yfinance schema change).
- Your original `stock.csv` was not uploaded, so Tasks 2-8 were verified on pipeline-built data, not your file.
- Fixture mode uses random synthetic data (stored in `data_*_SYNTHETIC_TEST/`, labelled everywhere) purely for testing; numbers from it mean nothing.
