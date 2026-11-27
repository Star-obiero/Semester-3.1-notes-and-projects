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


---

# Market Structure upgrade - change report

## Summary
Added a descriptive "Market Structure & Forward-Looking Context" analysis (price structure, support/resistance zones, moving averages, event
calendar, freshness monitor, three charts, report section A-F) and wired it into acquisition, data-quality, dashboard, report export and journal.
No existing feature was removed; existing tests (28) are unchanged and pass. 55 new tests added (83 total).

## Files created
`research/structure.py`, `levels.py`, `mastructure.py`, `eventcal.py`, `msfreshness.py`, `ms_plots.py`, `ms_report.py`, `ms_runner.py`,
`tests/test_market_structure.py`, `tools/ms_cells.py`, `tools/add_market_structure.py`, `config/event_calendar_template.csv`.

## Files modified
* `research/config.py` - `MarketStructureSettings` dataclass + `ResearchConfig.ms` + validation.
* `research/storage.py` - `events` raw category; **portability fix**: manifest paths written on Windows (`data\raw\...`) were not found on Linux/macOS/Colab
  or after moving `data_dir`, so cache lookups silently missed. Now normalised (existing behaviour unchanged where paths already resolved).
* `research/dashboard.py` - appends optional `ms_rows` to the summary table (unchanged when absent).
* `research/journal.py` - `merge_market_structure()` (appends, never overwrites your text).
* `tools/build_notebook.py` - calls the shared `apply_upgrade()`; the shipped notebook was patched with the same function (8 new cells, 5 anchored text insertions).
* `README.md`, `.gitignore`.

## New dependencies
None (plotly, pandas, numpy, scipy, nbformat already required). Chrome/kaleido are NOT needed.

## Data sources
Prices: the pipeline's existing frame (no re-download). Earnings dates/headlines/SEC filings: already fetched by the existing pipeline.
New: FRED release calendar (needs key), Federal Reserve FOMC calendar page, optional manual CSV. All cached in `data/raw/events` via `DataStore`.

## How each analysis is calculated
* **Swings**: fractal pivots (extreme of N bars each side), alternating, filtered by a minimum move in ATRs; confirmed only N bars later (no look-ahead).
* **Structure**: per window compare consecutive swing highs/lows (equal if within 0.5 x median ATR). HH+HL = uptrend; LH+LL = downtrend; all equal = sideways;
  conflicting = mixed; <2 swings of each type or <90% data = insufficient. If price has already traded through the last confirmed swing, the stale direction is downgraded to mixed.
* **Zones**: swing points clustered by ATR-scaled distance (width capped), padded by 0.25 ATR; touch episodes counted from High/Low overlap; each judged reaction / close-through / inconclusive by closes in the following 10 bars.
* **Moving averages**: SMA of Close; slope = % change over 20 bars vs a band of 0.25 x daily sigma x sqrt(20); crossover = sign change of fast-slow persisting >= 3 bars.
* **Events**: never fabricated; third-party dates = Estimated; Confirmed needs an official schedule or a source URL; unreachable sources are listed in the coverage table.
* **Freshness**: business-day lag of the last bar (Fresh <=1, Delayed <=4, Stale >4) for price-derived data; retrieval age for event feeds.

## Limitations and known issues
* **Event APIs and the FOMC page parser could not be tested against live services here** (sandbox network is restricted). They are unit-tested with mocked responses; the FRED
  endpoint shape and the Fed page layout are assumptions from documentation/memory. FRED release names are validated before use; an unparseable Fed page becomes an explicit failure, not an empty "success".
  First live run: check the coverage table.
* **Charts were verified structurally (traces, ranges, buttons, shapes) and by executing the notebook, but not visually** - no browser was available to render them.
* Earnings calls, guidance, investor days, regulatory and Treasury dates have no free automated feed: manual CSV only. The calendar will usually report itself as incomplete - by design.
* Business-day lag ignores market holidays (may say Delayed after a long weekend). Daily bars may be partial intraday; a heuristic flags suspiciously low last-bar volume.
* Wider zones collect more touches mechanically; "stronger" is a historical-interaction label only. Thresholds are defensible defaults, not tuned or back-tested.
* Single-ticker view: no benchmark/sector comparison in this module. Swing classification lags by design (N-bar confirmation); the stale-sequence check mitigates but does not remove this.
* Extreme moves in the sample data (NVDA: -14% on 2026-11-20, +31.5% on 2026-11-23) are flagged for second-source verification; the module cannot tell whether they are real.
