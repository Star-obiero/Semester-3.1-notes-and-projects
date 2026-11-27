# Stock-CFD Research Pipeline (upgrade of "Finance 101 - Stocks Data Analysis and Visualization")

Research support only: no broker connection, no orders, no buy/sell signals, no leverage advice.

## Run
1. `pip install -r requirements.txt`
2. (Recommended) copy `config/.env.example` to `.env` and set `SEC_USER_AGENT="Your Name you@example.com"` (enables fundamentals, filings, 8-K events). `FRED_API_KEY` is optional.
3. Open `Finance 101 - ... - Upgraded.ipynb` with the working directory = this folder. Edit the **configuration cell** (tickers, benchmark, selected company, dates, windows, RVOL thresholds, DCF assumptions). Kernel > Restart & Run All.
4. Optional: put your original `stock.csv` next to the notebook (used for Tasks 2-8), fill `config/cfd_context.csv` from `config/cfd_context_template.csv`, and add manual events to `config/news_import.csv`.
5. Tests: `python -m pytest tests -q` (26 tests, offline).

## Layout
- `research/` modules: `config`, `storage` (raw/processed/cache/merge), `freshness`, `prices`, `macro`, `fundamentals` (SEC), `quality`, `analytics`, `volume`, `valuation`, `events`, `extras`, `cfd`, `journal`, `dashboard`, `plots`, `fixtures` (TEST ONLY).
- `data/raw/{prices,fundamentals,macro,news}` timestamped, never overwritten, `data/raw/manifest.csv` append-only log; `data/processed/` (+`archive/`, `revisions_*.csv`); `data/reports/` timestamped dashboard/freshness/quality/config outputs and the journal.
- `tools/build_notebook.py` regenerates the notebook from your original file.

## Credentials
| Item | Needed for | Required? |
|---|---|---|
| `SEC_USER_AGENT` (a contact string, not a key) | SEC fundamentals, filings, 8-K events, valuation, DCF | Required for those sections |
| `FRED_API_KEY` | Vendor update timestamps for macro series | Optional |
Everything else is keyless. Secrets are read from environment/`.env` only and never printed or saved to reports.

## Data sources and limitations
- **Yahoo Finance via `yfinance`** (primary prices): unofficial, personal-use, no SLA, can break or rate-limit. End-of-day/delayed; the latest bar may be a partial session. Adjusted Close provided.
- **Stooq** (fallback): end-of-day CSV, **no Adjusted Close** (reported as "Close"), different split/dividend handling; availability can vary.
- **SEC EDGAR** (official): needs the contact string; XBRL tags vary by company, non-US filers and unusual tags may be partial. Fiscal Q4 / cash-flow quarters are *derived* (flagged); derived EPS is approximate. Share count is the cover-page figure. Filings are as originally filed (splits not retro-adjusted in older points).
- **FRED**: latest *available* observation; monthly data lags and is revised; release dates only with an API key.
- **Headlines, earnings dates, 13F holders, analyst data, forward EPS** (`yfinance`): third-party, unofficial, may be missing; always labelled *unverified*. 13F data lags up to ~45 days.
- **Not provided automatically**: CFD contract specs (manual from Deriv), real-time quotes, industry-average multiples, intraday/tape data.
- Volume is consolidated end-of-day volume; indicators cannot identify participants.


---

## Market Structure & Forward-Looking Context (added module)

Answers: *what is the price structure, which way has it moved, where are historical support/resistance zones, what do the 20/50/100/200 moving
averages show, what scheduled events could change volatility, and how fresh/reliable is the data?* It is **descriptive only** - no predictions,
no buy/sell calls, no guaranteed levels (a text linter in the test-suite enforces the wording).

**Run it**
* Notebook: the new section is `TASK #19B` (event-calendar acquisition runs right after the other acquisition cells). Run the notebook as usual.
  The section also feeds the dashboard table (Task 22), the exports (Task 23) and the journal entry (Task 21, auto-text is *appended* to your fields).
* Stand-alone: `python -m research.ms_runner NVDA` (add `--no-extras` to skip third-party lookups, `--refresh` to bypass cache age). Reuses cached prices.
* Patching another copy of the notebook: `python tools/add_market_structure.py my.ipynb --out my_new.ipynb` (idempotent).
* Tests: `python -m pytest tests -q`.

**Settings** live in `cfg.ms` (`research/config.py`): window lengths, swing sensitivity, MA periods, crossover pairs, zone clustering/reaction thresholds,
event horizon, freshness thresholds.

**Optional inputs**
* `FRED_API_KEY` (env/`config/.env`): enables CPI / jobs / GDP / PCE release dates. Without it those rows say *UNAVAILABLE*.
* `config/event_calendar.csv` (copy `config/event_calendar_template.csv`): earnings calls, guidance, investor days, regulatory and Treasury dates.
  A row is only *Confirmed* if it has a source URL.

**How to read the outputs**
| Section | Meaning |
|---|---|
| A. Price structure | Per window (20/60/120 sessions): classification from swing highs/lows, measured change, where the close sits in the range. *Insufficient evidence* and *Mixed* are normal, honest answers. |
| B. Support & resistance | Historical **zones** (lower/upper edge), touch episodes, past reactions vs close-throughs, first/last observed, distance from the latest close (abs, %, ATR). "Stronger" = more past reactions, not a promise. |
| C. Moving averages | Price vs each average, slope (rising/falling/relatively flat vs a volatility-scaled band), ordering, crossover history with a **baseline row** so crossings are not mistaken for signals. |
| D. Catalysts | Upcoming/recent events with date status (Confirmed / Estimated / Unverified), source, URL, retrieval time, and a **coverage table** listing what could not be collected. |
| E. Data reliability | Freshness label (Fresh / Delayed / Stale / Missing / Unable to verify) per dataset, plus flags (extreme moves, possibly partial last bar). |
| F. Conflicting evidence | Every automated disagreement between indicators, with its evidence. |

**Known limitations** - see `CHANGE_REPORT.md` ("Market Structure upgrade").
