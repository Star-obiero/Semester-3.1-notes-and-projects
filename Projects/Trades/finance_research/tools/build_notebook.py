"""Builds the upgraded notebook from the ORIGINAL notebook (kept untouched) + new cells.
Usage: python tools/build_notebook.py <original.ipynb> <output.ipynb>
"""
import json, sys, textwrap, uuid
import nbformat
from nbformat.v4 import new_markdown_cell, new_code_cell

SRC, DST = sys.argv[1], sys.argv[2]
orig = json.load(open(SRC, encoding="utf-8"))
O = ["".join(c["source"]) for c in orig["cells"]]          # original cell sources by index

cells = []
def md(t): cells.append(new_markdown_cell(textwrap.dedent(t).strip("\n")))
def code(t, guard=None, why=None):
    """Optionally wrap in `if <guard>:` so the notebook degrades gracefully when data is unavailable."""
    t = textwrap.dedent(t).strip("\n")
    if guard:
        body = textwrap.indent(t, "    ")
        t = f"if {guard}:\n{body}\nelse:\n    skip({why!r})"
    cells.append(new_code_cell(t))
def orig_md(i): cells.append(new_markdown_cell(O[i]))

# =====================================================================================================
# 0. TITLE / OVERVIEW  (original cells 0-1 preserved)
# =====================================================================================================
orig_md(0)
orig_md(1)
md('''
**UPGRADED EDITION - Automated Stock-CFD Research & Market Analysis System**

This notebook keeps every section of the original *Finance 101* project (Tasks 1-8, mini-challenges, plots) and extends it
into a reusable research pipeline: configurable data acquisition, freshness monitoring, data-quality checks, returns / risk /
trend / benchmark / correlation analytics, volume research, SEC-sourced fundamentals, valuation, macro context, news & events,
a CFD research checklist, a research journal and a consolidated dashboard.

> **Scope & limits.** Research support only. It never connects to a broker, never places orders, and produces no buy/sell
> signals or leverage advice. Historical statistics are descriptive, not predictive. Volume indicators show *unusual activity*
> and cannot identify who is trading. Data is end-of-day/delayed and is **never** presented as real-time.

**Run order:** run top-to-bottom (Kernel > Restart & Run All). Edit settings **only** in the configuration cell below.
Every code cell is guarded: if a data source fails, the failure is shown in the Data Freshness table and dependent cells print a
`SKIPPED` line instead of fabricating numbers.

| Part | Content |
|---|---|
| 2A-2D | Configuration, imports, data acquisition, freshness monitor, data-quality report |
| Tasks 2-8 | Original project (corrected & upgraded) |
| 9-13 | Price, returns, risk, trend, benchmark, correlation, **Institutional Activity & Volume Research** |
| 14-16 | Fundamentals, valuation (incl. DCF), Market & Macroeconomic Context |
| 17-20 | News & events, CFD research context, research journal, final dashboard |
''')

# =====================================================================================================
# 2A. CONFIG
# =====================================================================================================
md('''
# STEP 0: SETUP (Colab / Jupyter)
The notebook needs the `research/` package that ships beside it (`finance_research.zip`). This cell finds it automatically. **In Google Colab:** run it, then click *Choose files*
and upload `finance_research.zip` (or mount Drive and keep the folder at `MyDrive/finance_research`). Locally: just open the notebook from inside the `finance_research` folder.
Colab storage is temporary - copy `data/reports/` (and your journal) to Drive if you want to keep them.
''')
code('''
import os, sys, zipfile, subprocess
from pathlib import Path

def _find_project():
    here = Path.cwd()
    for base in (here, here.parent, Path("/content/finance_research"), Path("/content"),
                 Path("/content/drive/MyDrive/finance_research")):
        if (base / "research" / "config.py").is_file():
            return base
    return None

PROJECT_DIR = _find_project()
if PROJECT_DIR is None:
    try:                                             # Google Colab: ask for the zip
        from google.colab import files
        print("Project folder not found. Upload finance_research.zip now ...")
        for name in files.upload():
            if name.lower().endswith(".zip"):
                zipfile.ZipFile(name).extractall("/content")
        PROJECT_DIR = _find_project()
    except ImportError:
        pass
if PROJECT_DIR is None:
    raise ModuleNotFoundError("Cannot find the 'research' package. Put this notebook inside the finance_research folder "
                              "(or upload finance_research.zip in Colab) and re-run this cell.")
os.chdir(PROJECT_DIR)
sys.path.insert(0, str(PROJECT_DIR))
for pkg in ("yfinance", "seaborn", "plotly", "scipy", "jinja2"):   # install only what is missing (Colab usually lacks yfinance upgrades)
    try:
        __import__(pkg)
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", pkg], check=False)
print("Project folder:", PROJECT_DIR)
''')

md('''
# TASK #2A: CONFIGURATION & RESEARCH SETTINGS
**This is the only cell you normally need to edit.** Secrets (API keys / SEC contact string) are *never* typed here: put them in
environment variables or a local `.env` file (see `config/.env.example`). Windows are in *periods of the chosen frequency*
(trading days when `frequency="1d"`).
''')
code('''
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))          # the `research/` package lives next to this notebook
from research.config import ResearchConfig, DEFAULT_DCF

cfg = ResearchConfig(
    # ---- instruments ---------------------------------------------------------------------------
    tickers=["AAPL", "BA", "T", "MGM", "AMZN", "IBM", "TSLA", "GOOG"],   # original universe (change freely)
    benchmark="^GSPC", benchmark_label="sp500",                          # Yahoo symbol of the S&P 500 + column label
    selected_ticker="AAPL",                                              # company for fundamentals/valuation/dashboard
    peer_tickers=None,                                                   # None -> the other tickers above (user-defined peers)
    # ---- history & frequency -------------------------------------------------------------------
    start_date="2012-01-01", end_date=None, frequency="1d",              # '1d' | '1wk' | '1mo'
    # ---- analysis windows ------------------------------------------------------------------------
    ma_windows=[20, 50, 200], rolling_return_window=63, vol_window=21, corr_window=63,
    high_corr_threshold=0.70, risk_free_rate=0.0,
    # ---- volume research ---------------------------------------------------------------------------
    rvol_window=20, rvol_thresholds={"elevated": 1.5, "high": 2.0, "extreme": 3.0}, rvol_flag_level="high",
    large_move_pct=2.0, low_volume_rvol=0.7, cmf_window=20,
    # ---- data sources & cache ------------------------------------------------------------------
    price_providers=["yahoo", "stooq"],      # tried in this order
    data_dir="data", force_refresh=False,     # force_refresh=True ignores cache age (raw snapshots are never overwritten)
    fetch_peer_fundamentals=True, news_items=25,
)
# Transparent DCF *assumptions* (yours, not sourced data) - edit freely
cfg.dcf = {**DEFAULT_DCF, "discount_rate": 0.09, "terminal_growth": 0.025, "projection_years": 5,
           "scenarios": {"bear": 0.02, "base": 0.06, "bull": 0.10}}

cfg.load_secrets()      # FRED_API_KEY, SEC_USER_AGENT from environment / .env (values are never printed)
cfg.validate()

# ---- other user settings / file locations -----------------------------------------------------------
LEGACY_CSV_PATH  = "stock.csv"                       # your original CSV; used for Tasks 2-8 if present
LEGACY_FOCUS     = "AMZN"                            # stock used in the original mini-challenges
CFD_CONTEXT_PATH = "config/cfd_context.csv"          # your manually verified Deriv contract details
MANUAL_NEWS_PATH = "config/news_import.csv"          # optional manual news / events import
JOURNAL_PATH     = str(cfg.path("reports", "research_journal.csv"))
CHART_LOOKBACK_BARS = 500                            # bars shown in candlestick / indicator charts

print("Selected:", cfg.selected_ticker, "| benchmark:", cfg.benchmark, "| universe:", cfg.tickers)
print("Period:", cfg.start_date, "->", cfg.end_date or "latest", "| frequency:", cfg.frequency,
      "| periods/year:", cfg.periods_per_year)
print("Credentials:", cfg.secrets_status())
if cfg.offline_fixtures:
    print("\\n*** OFFLINE FIXTURE MODE (TEST ONLY): synthetic data, stored in", cfg.data_dir, "***")
''')

md('# TASK #2B: IMPORT LIBRARIES')
code('''
# Original imports kept (pandas, matplotlib, numpy, seaborn, scipy.stats, plotly); unused `copy` removed.
import warnings
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
from scipy import stats
import plotly.express as px
import plotly.figure_factory as ff
import plotly.graph_objects as go
from IPython.display import display, Markdown

from research.storage import DataStore
from research.freshness import FreshnessMonitor
from research import (prices as P, macro as M, fundamentals as F, quality as Q, analytics as A, volume as V,
                      valuation as VAL, events as E, extras as X, cfd as C, journal as J, dashboard as D,
                      plots as PL, fixtures as FX)

warnings.filterwarnings("ignore", category=FutureWarning)
pd.set_option("display.float_format", lambda v: f"{v:,.4f}")
pd.set_option("display.max_columns", 40)
pd.set_option("display.width", 200)
plt.rcParams.update({"figure.figsize": (13, 5), "axes.grid": True, "grid.alpha": 0.3})

def skip(msg):
    """Uniform notice used by guarded cells when required data is unavailable."""
    print(f"SKIPPED - {msg} (see the Data Freshness table for the cause)")

def style_status(df):
    """Colour status columns (green OK / amber WARN / red FAIL). Falls back to the plain table if jinja2 / Styler is unavailable."""
    col = {"OK": "background-color:#d9f2d9", "WARN": "background-color:#fff0c2", "FAIL": "background-color:#f8d0d0"}
    cols = [c for c in df.columns if c in ("quality_status", "Status")]
    try:
        if not cols:
            return df
        sty = df.style
        apply_ = getattr(sty, "map", None) or sty.applymap       # Styler.map needs pandas >= 2.1
        return apply_(lambda v: col.get(v, ""), subset=cols)
    except Exception:
        return df
''')

# =====================================================================================================
# 2C. DATA ACQUISITION
# =====================================================================================================
md('''
# TASK #2C: AUTOMATED DATA ACQUISITION
Modular providers with source priority: **official filings/government** (SEC EDGAR, FRED) > established providers (Yahoo Finance via
`yfinance`, Stooq fallback) > aggregators (headlines, flagged *unverified*). Raw downloads are saved once, to timestamped files under
`data/raw/<category>/` (never overwritten) with an append-only manifest; fresh cache is reused to avoid repeat calls; processed data
is rebuilt after validation (previous version archived, restated values logged). Failed sources are recorded and the run continues.
No paywalls or access controls are bypassed.
''')
code('''
store = DataStore(cfg)
monitor = FreshnessMonitor(cfg.stale_after_business_days)
FIXTURES = cfg.offline_fixtures
SRC_LABEL = {"macro": "FRED", "sec": "SEC EDGAR", "news": "Yahoo Finance (yfinance)", "extras": None}
providers = None
if FIXTURES:
    display(Markdown("## SYNTHETIC TEST FIXTURES ACTIVE - NOT MARKET DATA\\nEvery number below is random test data used only to verify the pipeline."))
    cfg.price_providers = ["SYNTHETIC-FIXTURE"]
    providers = {"SYNTHETIC-FIXTURE": FX.fixture_price_provider}
    SRC_LABEL = {k: FX.LABEL for k in SRC_LABEL}

frames = P.load_all_prices(cfg, store, monitor, providers)     # {symbol: OHLCV DataFrame}, failures skipped & recorded
print("Retrieved price history for:", list(frames) or "NOTHING (all price sources failed)")
''')
code('''
macro_fetcher = FX.fixture_fred if FIXTURES else M.fetch_fred_series
macro = M.get_macro(cfg, store, monitor, fetcher=macro_fetcher, source_label=SRC_LABEL["macro"])
print("Macro series retrieved:", list(macro) or "none")
''')
code('''
sec_fetchers = FX.fixture_sec_fetchers(cfg.tickers) if FIXTURES else None
fund_targets = [cfg.selected_ticker] + (cfg.peers if cfg.fetch_peer_fundamentals else [])
fund = {t: F.get_fundamentals(t, cfg, store, monitor, fetchers=sec_fetchers, source_label=SRC_LABEL["sec"]) for t in fund_targets}
print("Fundamentals retrieved for:", [t for t, r in fund.items() if r["ok"]] or "none",
      "| failed:", [t for t, r in fund.items() if not r["ok"]])
''')
code('''
news_fetcher = FX.fixture_news if FIXTURES else E.fetch_yahoo_news
news = E.get_news(cfg.selected_ticker, cfg, store, monitor, fetcher=news_fetcher, source_label=SRC_LABEL["news"])
extras = X.get_extras(cfg.selected_ticker, cfg, store, monitor,
                      ticker_factory=FX.FakeTicker if FIXTURES else None, source_label=SRC_LABEL["extras"])
manual_events = E.load_manual_events(MANUAL_NEWS_PATH, monitor)
sec_events = fund[cfg.selected_ticker].get("filings", pd.DataFrame()) if fund.get(cfg.selected_ticker, {}).get("ok") else pd.DataFrame()
print("Headlines:", len(news), "| SEC filings listed:", len(sec_events), "| manual events:", len(manual_events))
''')

md('''
## Data Freshness Monitor
One row per dataset: source, retrieval time, latest observation, reporting period, publication date, frequency, **delay class**,
quality and error status. Classes are deliberately conservative: free sources are *end-of-day / delayed* - nothing here is called real-time.
''')
code('''
freshness = monitor.table()
display(style_status(freshness) if len(freshness) else freshness)
n_fail = len(monitor.failures())
print(f"{len(freshness)} datasets tracked | {n_fail} with errors/warnings in error_status | retrieved (UTC): {pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M}")
if n_fail:
    display(Markdown("**Sources with errors** (the run continues with whatever is available; missing data is never replaced or zero-filled):"))
    display(monitor.failures()[["dataset", "source", "error_status", "quality_status"]])
''')

# =====================================================================================================
# 2D. DATA QUALITY
# =====================================================================================================
md('''
# TASK #2D: DATA QUALITY REPORT
Checks types, missing values, duplicates, invalid / non-positive prices, OHLC consistency, ordering, range, gaps (relative to the
other symbols' calendars) and unexpected columns. Suspicious rows are **flagged, never silently deleted**; analytics use a copy in which
non-positive prices are masked to NaN.
''')
code('''
PRICES_OK = len(frames) > 0
if PRICES_OK:
    qsummary, qdetail = Q.quality_report(frames)
    QUALITY_STATUS = Q.overall_status(qsummary)
    display(style_status(qsummary))
    print("Overall price-data quality:", QUALITY_STATUS)
    flagged = {s: d for s, d in qdetail.items() if len(d)}
    for s, d in list(flagged.items())[:3]:
        display(Markdown(f"**{s}: {len(d)} flagged rows** (first 8) - kept in raw data, reported here"))
        display(d.head(8))
else:
    qsummary, qdetail, QUALITY_STATUS = pd.DataFrame(), {}, "FAIL (no price data)"
    skip("no price data retrieved")
''')

# prepare analysis frames
md('''
### Analysis frames
Returns are computed on **Adjusted Close when the source provides it** (so splits and dividends are reflected), otherwise on Close - the
series used per symbol is reported below. Missing days stay `NaN` (never zero-filled).
''')
code('''
BENCH = cfg.benchmark_label
SEL = cfg.selected_ticker
aframes = {s: Q.analysis_frame(df) for s, df in frames.items()}
PRICES = P.wide(aframes).rename(columns={cfg.benchmark: BENCH}) if PRICES_OK else pd.DataFrame()
PRICES.index.name = "Date"
price_basis = pd.Series({(BENCH if s == cfg.benchmark else s): P.price_series_choice(df)[1] for s, df in aframes.items()}, name="Series used")
RETS = A.simple_returns(PRICES) if PRICES_OK else pd.DataFrame()
TICKERS_OK = [t for t in cfg.tickers if t in PRICES.columns]
SEL_OK = SEL in PRICES.columns
BENCH_OK = BENCH in PRICES.columns
MULTI_OK = len(TICKERS_OK) >= 2
FUND_OK = bool(fund.get(SEL, {}).get("ok", False))
MACRO_OK = len(macro) > 0
if PRICES_OK:
    display(price_basis.to_frame())
    print(f"Universe with data: {TICKERS_OK} | benchmark available: {BENCH_OK} | selected available: {SEL_OK}")
    print("Latest observation per symbol:", {c: str(PRICES[c].last_valid_index().date()) for c in PRICES.columns})
''')

# =====================================================================================================
# TASKS 2-8: ORIGINAL PROJECT (corrected)
# =====================================================================================================
md('''
---
# ORIGINAL PROJECT - TASKS 2-8 (preserved, corrected and upgraded)
Section numbering follows your original notebook. The original `stock.csv` path was a hard-coded Windows path
(`.\\\\stock.csv`) and `Date` was left as text; both are fixed. Each fix is marked **[FIX]** in the cell comments.
''')
md('#TASK #2: IMPORT DATASETS AND LIBRARIES')
code('''
# Read the stock data. List of the stocks considered in the original notebook:
# AAPL = Apple Stock | BA = Boeing | T = AT&T | MGM = MGM Resorts International (Hotel/Casino Industry)
# AMZN = Amazon | IBM = IBM | TSLA = Tesla Motors | GOOG = Google
# sp500 = US Stock Market (S&P 500 index of 500 large companies listed on U.S. exchanges)
# Check the list of S&P 500 companies here: https://en.wikipedia.org/wiki/List_of_S%26P_500_companies
#
# [FIX] original: pd.read_csv(".\\\\stock.csv") - Windows-only path, Date kept as text.
# Now: your CSV if it exists, otherwise the same wide layout is rebuilt from the data acquired above.
if Path(LEGACY_CSV_PATH).is_file():
    stock_df = pd.read_csv(LEGACY_CSV_PATH)
    LEGACY_SOURCE = f"your original CSV: {LEGACY_CSV_PATH}"
elif PRICES_OK:
    stock_df = PRICES.reset_index()
    LEGACY_SOURCE = "rebuilt from acquired data (see Data Freshness table)"
else:
    stock_df = pd.DataFrame(columns=["Date"])
    LEGACY_SOURCE = "none available"
stock_df["Date"] = pd.to_datetime(stock_df["Date"])                      # [FIX] parse dates
stock_df = stock_df.sort_values("Date").reset_index(drop=True)           # [FIX] sort and KEEP the result
LEGACY_OK = len(stock_df) > 2 and stock_df.shape[1] > 1
LEGACY_FOCUS = LEGACY_FOCUS if LEGACY_FOCUS in stock_df.columns else (stock_df.columns[1] if LEGACY_OK else None)
LEGACY_BENCH = BENCH if BENCH in stock_df.columns else None
print("stock_df source:", LEGACY_SOURCE)
stock_df
''')
code('''
# Sort the stock data by date  [FIX] the original cell sorted a temporary copy and discarded it; sorting is now applied above.
stock_df.sort_values(by=['Date']) if LEGACY_OK else skip("no data")
''')
code('''
# Print out the number of stocks
if LEGACY_OK:
    print("These is the number of stock:{}".format(len(stock_df.columns[1:])))
else:
    skip("no data")
''')
code('''
# Print the name of stocks
if LEGACY_OK:
    print("This are the stocks in question:")
    for i in stock_df.columns[1:]:
        print(i)
else:
    skip("no data")
''')
orig_md(8)
code('''
# Maximum price of the focus stock over the period (original: AMZN)
if LEGACY_OK:
    print(f"Maximum {LEGACY_FOCUS} price over the period: {stock_df[LEGACY_FOCUS].max():,.2f} on {stock_df.loc[stock_df[LEGACY_FOCUS].idxmax(), 'Date']:%Y-%m-%d}")
else:
    skip("no data")
''')
code('''
# Mean price per stock/index
stock_df.drop(columns=['Date']).mean() if LEGACY_OK else skip("no data")
''')
code('''
# Dispersion in dollar value (std of price level)
stock_df.drop(columns=['Date']).std() if LEGACY_OK else skip("no data")
''')
code('''
# [FIX] Mini-challenge answers computed from RETURNS (the original "average return" question was answered with a price mean).
if LEGACY_OK and LEGACY_BENCH:
    r = stock_df[LEGACY_BENCH].pct_change()
    ppy = cfg.periods_per_year
    print(f"{LEGACY_BENCH} average daily return: {r.mean()*100:.4f}% | annualised (x{ppy}, arithmetic): {r.mean()*ppy*100:.2f}% | "
          f"geometric CAGR: {((stock_df[LEGACY_BENCH].iloc[-1]/stock_df[LEGACY_BENCH].iloc[0])**(ppy/(len(r.dropna())))-1)*100:.2f}%")
    sd = stock_df.drop(columns=['Date']).std()
    print(f"Lowest dollar std: {sd.idxmin()} ({sd.min():,.2f}).  NOTE: dollar std mostly reflects price LEVEL; compare coefficient of variation below.")
    display((stock_df.drop(columns=['Date']).std() / stock_df.drop(columns=['Date']).mean()).rename("Coefficient of variation").to_frame())
else:
    skip("no benchmark data")
''')
code('''
stock_df.describe() if LEGACY_OK else skip("no data")
''')
orig_md(13)
code('''
# Check if data contains any null values
stock_df.isnull().sum() if LEGACY_OK else skip("no data")
''')
code('''
# Getting dataframe info
stock_df.info() if LEGACY_OK else skip("no data")
''')
code('''
# Define a function to plot the entire dataframe. Takes a dataframe (first column 'Date') and a title; performs visualization.
# [FIX] added axis labels, legend outside the plot, concise date axis and a ylabel parameter (signature stays backward compatible).
def show_plots(df, fig_title, ylabel="Price (USD)"):
    ax = df.plot(x='Date', figsize=(15, 7), linewidth=1, title=fig_title)
    ax.set_xlabel("Date")
    ax.set_ylabel(ylabel)
    ax.legend(loc="center left", bbox_to_anchor=(1.01, 0.5), frameon=False)
    ax.grid(alpha=0.3)
    plt.tight_layout()
    plt.show()
''')
code('''
# Plot the data
show_plots(stock_df, "RAW STOCK PRICES(WITHOUT NORMALIZATION)") if LEGACY_OK else skip("no data")
''')
orig_md(18)
code('''
stock_df.head() if LEGACY_OK else skip("no data")
''')
code('''
# [FIX] original used x[i][0] (a label lookup of key 0 - breaks on any non-default index and on a leading NaN).
# Now every column is rebased to 1.0 at its FIRST VALID observation.
def normalize(df):
    x = df.copy()
    for c in x.columns[1:]:
        valid = x[c].dropna()
        x[c] = x[c] / valid.iloc[0] if len(valid) else np.nan
    return x
''')
code('''
normalize(stock_df) if LEGACY_OK else skip("no data")
''')
code('''
show_plots(normalize(stock_df), 'NORMALIZED STOCK PRICES', ylabel="Price relative to first observation (1.0)") if LEGACY_OK else skip("no data")
''')
md('# TASK #4: PERFORM INTERACTIVE DATA VISUALIZATION')
code('''
# Interactive plotting with plotly. [FIX] added axis titles / unified hover; function name kept as in the original.
def interractive_plot(df, title, yaxis_title="Price (USD)"):
    fig = px.line(title=title)
    for col in df.columns[1:]:
        fig.add_scatter(x=df['Date'], y=df[col], name=col, line=dict(width=1))
    fig.update_layout(width=1000, height=500, xaxis_title="Date", yaxis_title=yaxis_title, hovermode="x unified")
    fig.show()
''')
code('''
# Plot interactive chart
interractive_plot(stock_df, 'Prices') if LEGACY_OK else skip("no data")
''')
orig_md(26)
code('''
# [FIX] the original titled the normalised chart 'Prices'
interractive_plot(normalize(stock_df), 'Normalized prices', yaxis_title="Price relative to first observation (1.0)") if LEGACY_OK else skip("no data")
''')
code('''
# Mini-challenge: 100 shares of the benchmark bought on 2020-02-19 - value change by 2020-03-23 (last close on/before each date).
# Hypothetical share-ownership illustration only (CFD profit/loss also depends on leverage, spread and financing).
def position_change(df, col, start, end, shares=100):
    s = df.set_index("Date")[col].dropna()
    a, b = s[s.index <= pd.Timestamp(start)], s[s.index <= pd.Timestamp(end)]
    if a.empty or b.empty or a.index[-1] < pd.Timestamp(start) - pd.Timedelta(days=7):
        return None
    return {"start_date": a.index[-1].date(), "start_price": a.iloc[-1], "end_date": b.index[-1].date(), "end_price": b.iloc[-1],
            "change_per_share": b.iloc[-1] - a.iloc[-1], "total_change": (b.iloc[-1] - a.iloc[-1]) * shares,
            "pct_change": (b.iloc[-1] / a.iloc[-1] - 1) * 100}
res = position_change(stock_df, LEGACY_BENCH, "2020-02-19", "2020-03-23") if LEGACY_OK and LEGACY_BENCH else None
print(res if res else "Not computable: benchmark data does not cover 2020-02-19 .. 2020-03-23 in the loaded dataset.")
''')
md('# TASK #5: CALCULATE INDIVIDUAL STOCKS DAILY RETURNS')
code('''
# Let's calculate daily return for a single security. Take the S&P500 as an example first.
df = stock_df[LEGACY_BENCH] if LEGACY_OK and LEGACY_BENCH else pd.Series(dtype=float)
df
''')
code('''
# Original loop kept (now positional .iloc so it is index-safe) and CROSS-CHECKED against the vectorised pct_change.
if len(df) > 2:
    df_daily_return = df.copy().astype(float)
    for j in range(1, len(df)):
        df_daily_return.iloc[j] = ((df.iloc[j] - df.iloc[j - 1]) / df.iloc[j - 1]) * 100
    df_daily_return.iloc[0] = 0
    assert np.allclose(df_daily_return.iloc[1:].dropna(), (df.pct_change() * 100).iloc[1:].dropna()), "loop and vectorised returns disagree"
    print("Loop result matches vectorised pct_change * 100.")
    display(df_daily_return)
else:
    skip("no benchmark data")
''')
orig_md(31)
code('''
# [FIX] BUG IN THE ORIGINAL: the denominator was df[j-1] - `j` was a stale variable left over from the previous cell's loop, so every
# AMZN return was divided by the same (wrong) price. The correct denominator is the previous day's price, df[i-1].
df = stock_df[LEGACY_FOCUS] if LEGACY_OK else pd.Series(dtype=float)
if len(df) > 2:
    df_daily_return = df.copy().astype(float)
    for i in range(1, len(df)):
        df_daily_return.iloc[i] = ((df.iloc[i] - df.iloc[i - 1]) / df.iloc[i - 1]) * 100
    df_daily_return.iloc[0] = 0
    assert np.allclose(df_daily_return.iloc[1:].dropna(), (df.pct_change() * 100).iloc[1:].dropna())
    display(df_daily_return)
else:
    skip("no data")
''')
md('# TASK #6: CALCULATE MULTIPLE STOCKS DAILY RETURNS')
code('''
# [FIX] the original filled the first row (and any gap) with 0, which injects fake zero-return days and biases mean/std/correlation.
# Missing returns now stay NaN; pass fill_first=True to reproduce the original display behaviour.
def daily_return(df, fill_first=False):
    out = df.copy()
    out.iloc[:, 1:] = df.iloc[:, 1:].pct_change(fill_method=None) * 100
    if fill_first:
        out.iloc[:, 1:] = out.iloc[:, 1:].fillna(0)
    return out
''')
code('''
# Get the daily returns (percent)
stocks_daily_return = daily_return(stock_df) if LEGACY_OK else pd.DataFrame(columns=["Date"])
stocks_daily_return
''')
orig_md(36)
code('''
# Daily returns vs time: static + interactive, and maximum daily return per asset
if LEGACY_OK:
    show_plots(stocks_daily_return, 'STOCKS DAILY RETURN', ylabel="Daily return (%)")
    interractive_plot(stocks_daily_return, 'STOCKS DAILY RETURN', yaxis_title="Daily return (%)")
    mx = stocks_daily_return.drop(columns=['Date']).max()
    print(f"Maximum daily return: {mx.max():.2f}% ({mx.idxmax()}) on {stocks_daily_return.loc[stocks_daily_return[mx.idxmax()].idxmax(), 'Date']:%Y-%m-%d}")
    display(mx.rename("Max daily return (%)").to_frame())
else:
    skip("no data")
''')
md('# TASK #7: CALCULATE THE CORRELATIONS BETWEEN DAILY RETURNS')
code('''
# Daily Return Correlation (NaN first row is excluded automatically - no fake zero)
cm = stocks_daily_return.drop(columns=['Date']).corr() if LEGACY_OK else pd.DataFrame()
''')
code('''
if LEGACY_OK:
    plt.figure(figsize=(10, 10))
    sns.heatmap(cm, annot=True, fmt=".2f", cmap="RdBu_r", vmin=-1, vmax=1, center=0, square=True, cbar_kws={"label": "Pearson correlation"})
    plt.title("Daily return correlation")
    plt.show()
else:
    skip("no data")
''')
orig_md(42)
md('''
**Original notes (preserved):** *1. IBM, GOOG - 2. 0.27: low because the industries are not related; Amazon deals with online sales while BA deals with
hotels - 3. 0.55: almost ranging the same because both may be in the same field; BA deals with hotels while MGM deals with traveling.*

**Reviewer correction:** BA is **Boeing** (aerospace & defence), not a hotel business; MGM is **MGM Resorts** (hotels/casinos). Those hand-typed answers could
not be verified without the original `stock.csv`, so the cell below recomputes them live from the loaded data. Correlation measures co-movement of
returns, not business similarity - cyclical travel/leisure exposure and the broad market factor explain much of BA-MGM co-movement.
''')
code('''
if LEGACY_OK and LEGACY_BENCH:
    print(f"Top 2 positively correlated with {LEGACY_BENCH}:", cm[LEGACY_BENCH].drop(LEGACY_BENCH).nlargest(2).round(3).to_dict())
    for a_, b_ in (("AMZN", "BA"), ("MGM", "BA")):
        if a_ in cm and b_ in cm:
            print(f"Correlation {a_}-{b_}: {cm.loc[a_, b_]:.2f}")
else:
    skip("no data")
''')
md('# TASK #8: PLOT THE HISTOGRAM FOR DAILY RETURNS')
code('''
# Histogram of daily returns. Returns are roughly bell-shaped but have fat tails (see Section 9 for skew/kurtosis).
if LEGACY_OK:
    stocks_daily_return.hist(figsize=(10, 10), bins=40)
    plt.suptitle("Daily return histograms (%)", y=1.0)
    plt.tight_layout()
    plt.show()
else:
    skip("no data")
''')
orig_md(47)
orig_md(48)
code('''
# Computed check for the T vs TSLA question (std of daily returns, % and 1st/99th percentile)
if LEGACY_OK and {"T", "TSLA"} <= set(stocks_daily_return.columns):
    display(stocks_daily_return[["T", "TSLA"]].agg(["std", lambda s: s.quantile(.01), lambda s: s.quantile(.99), "min", "max"]).rename(index={"<lambda>": "pctile"}))
else:
    skip("T / TSLA not in the loaded data")
''')
code('''
# Group all data returns together in a list (NaN removed; plotly's distplot cannot take NaN)
if LEGACY_OK:
    df_hist = stocks_daily_return.drop(columns=['Date'])
    data = [df_hist[i].dropna().values for i in df_hist.columns]
else:
    df_hist, data = pd.DataFrame(), []
print(f"{len(data)} return series prepared")
''')
code('''
# Figure factory distplot. Extreme gains/losses (e.g. BA, TSLA, MGM) indicate higher risk - quantified in Section 9.
if data:
    if hasattr(ff, "create_distplot"):                      # original approach (plotly < 6)
        fig = ff.create_distplot(data, list(df_hist.columns), show_hist=False, show_rug=False)
    else:                                                   # [FIX] removed in newer plotly: equivalent KDE curves via scipy
        fig = go.Figure()
        for name_, arr in zip(df_hist.columns, data):
            xs = np.linspace(np.percentile(arr, 0.2), np.percentile(arr, 99.8), 300)
            fig.add_scatter(x=xs, y=stats.gaussian_kde(arr)(xs), name=name_, mode="lines", line=dict(width=1.2))
    fig.update_layout(title="Daily return distributions (%)", xaxis_title="Daily return (%)", yaxis_title="Density", height=450)
    fig.show()
else:
    skip("no data")
''')

# =====================================================================================================
# 9. HISTORICAL PRICE ANALYSIS
# =====================================================================================================
md('''
---
# TASK #9: HISTORICAL PRICE ANALYSIS
OHLC + volume for the selected company, daily movement, and normalised multi-stock / benchmark comparison.
''')
code('''
sdf = aframes[SEL]
print(f"{SEL}: {len(sdf)} observations, {sdf.index.min().date()} -> {sdf.index.max().date()} | returns use: {price_basis[SEL]}")
display(sdf.tail(8))
view = sdf.dropna(subset=["Open", "High", "Low", "Close"]).tail(CHART_LOOKBACK_BARS)
ma = A.moving_averages(sdf["Close"], cfg.ma_windows).loc[view.index]
PL.candlestick_volume(view, f"{SEL} - OHLC, moving averages and volume (last {len(view)} bars; MAs on Close)", ma).show()
''', guard="SEL_OK", why="selected ticker has no price data")
code('''
# Daily price movement: close-to-close return and intraday High-Low range
view = sdf.tail(CHART_LOOKBACK_BARS)
ret_pct = sdf["Close"].pct_change(fill_method=None).loc[view.index] * 100
rng_pct = (view["High"] - view["Low"]) / view["Close"] * 100
fig, ax = plt.subplots(2, 1, figsize=(13, 7), sharex=True)
ax[0].bar(view.index, ret_pct, width=1.0, color=np.where(ret_pct >= 0, "tab:green", "tab:red"))
ax[0].set_ylabel("Daily return (%)"); ax[0].set_title(f"{SEL} - daily price movement")
ax[1].plot(view.index, rng_pct, lw=0.9); ax[1].set_ylabel("High-Low range (% of close)"); ax[1].set_xlabel("Date")
plt.tight_layout(); plt.show()
''', guard="SEL_OK", why="selected ticker has no price data")
code('''
# Normalised comparison: all series rebased to 100 at the first date on which EVERY series has data (log scale)
cols_cmp = TICKERS_OK + ([BENCH] if BENCH_OK else [])
common = PRICES[cols_cmp].dropna()
norm = common / common.iloc[0] * 100
PL.plotly_lines(norm, f"Normalised prices (100 = {common.index[0].date()}, first date all series have data; log scale)",
                "Rebased price (log)", height=500, dash_cols=[BENCH], log_y=True).show()
''', guard="MULTI_OK", why="needs at least two tickers with data")

# =====================================================================================================
# 10. RETURNS & PERFORMANCE
# =====================================================================================================
md('''
---
# TASK #10: RETURNS & PERFORMANCE ANALYSIS
**Assumptions (annualised metrics):** `periods_per_year` = 252 (daily) / 52 / 12 from the chosen frequency. *CAGR* = (P_end/P_start)^(ppy/n_returns) - 1 on the
asset's own valid history. *Mean daily* is arithmetic. *Volatility* = sample std x sqrt(ppy). *Sharpe* = (CAGR - rf)/vol with rf = `cfg.risk_free_rate`.
Returns on Adjusted Close include dividends/splits where the source provides them (see "Series used"); otherwise they are price returns.
Different assets have different start dates, so a **common-window** table is shown for a fair comparison.
''')
code('''
cols_cmp = TICKERS_OK + ([BENCH] if BENCH_OK else [])
perf_full = A.performance_table(PRICES[cols_cmp], cfg.periods_per_year, cfg.risk_free_rate)
display(Markdown("**Each asset over its own history**"))
display(perf_full.round(2))
common = PRICES[cols_cmp].dropna()
perf_common = A.performance_table(common, cfg.periods_per_year, cfg.risk_free_rate)
display(Markdown(f"**Common window {common.index[0].date()} -> {common.index[-1].date()}** (identical dates for all assets)"))
display(perf_common.round(2))
''', guard="PRICES_OK and len(TICKERS_OK) >= 1", why="no price data")
code('''
cum = A.cumulative_returns(common.pct_change().dropna()) * 100
PL.plotly_lines(cum, "Cumulative return over the common window", "Cumulative return (%)", height=480, dash_cols=[BENCH], hline=0).show()
order = perf_common.sort_values("CAGR %", ascending=False)
fig, ax = plt.subplots(1, 2, figsize=(14, 4.5))
ax[0].bar(order.index, order["Total return %"].astype(float)); ax[0].set_title("Total return (common window, %)"); ax[0].tick_params(axis="x", rotation=45)
ax[1].bar(order.index, order["CAGR %"].astype(float), color="tab:orange"); ax[1].set_title("Annualised return (CAGR, %)"); ax[1].tick_params(axis="x", rotation=45)
plt.tight_layout(); plt.show()
''', guard="PRICES_OK and len(TICKERS_OK) >= 1 and len(common) > 3", why="no overlapping price history")

# =====================================================================================================
# 11. RISK & VOLATILITY
# =====================================================================================================
md('''
---
# TASK #11: RISK & VOLATILITY ANALYSIS
Daily/annualised/rolling/downside volatility, drawdowns, return distributions and a cross-asset risk comparison.
> **Historical risk metrics are not guarantees of future risk.** Volatility regimes shift, tails are fatter than a normal curve implies,
> and gap risk (overnight/weekend/earnings) matters especially for leveraged CFDs.
''')
code('''
RV = A.rolling_volatility(RETS[cols_cmp], cfg.vol_window, cfg.periods_per_year) * 100
PL.plotly_lines(RV, f"Rolling {cfg.vol_window}-period annualised volatility", "Annualised volatility (%)", height=450, dash_cols=[BENCH]).show()
''', guard="PRICES_OK and len(TICKERS_OK) >= 1", why="no price data")
code('''
DD = pd.DataFrame({c: A.drawdown_series(PRICES[c]) for c in cols_cmp}) * 100
fig, ax = plt.subplots(figsize=(13, 5))
for c in DD.columns:
    ax.plot(DD.index, DD[c], lw=2.0 if c == SEL else 0.8, alpha=1 if c in (SEL, BENCH) else 0.55, label=c, ls=":" if c == BENCH else "-")
ax.fill_between(DD.index, DD[SEL], 0, alpha=0.15) if SEL in DD else None
ax.set_title("Drawdown from running peak"); ax.set_xlabel("Date"); ax.set_ylabel("Drawdown (%)"); ax.legend(ncol=3, fontsize=8, frameon=False)
plt.tight_layout(); plt.show()
if SEL_OK:
    md_ = A.max_drawdown(PRICES[SEL])
    print(f"{SEL} maximum drawdown {md_['max_drawdown']*100:.1f}%: peak {md_['peak'].date()} -> trough {md_['trough'].date()} -> "
          f"recovery {md_['recovery'].date() if md_['recovery'] is not None else 'not yet recovered'}")
''', guard="PRICES_OK and len(TICKERS_OK) >= 1", why="no price data")
code('''
def dist_stats(r):
    r = r.dropna()
    var5 = r.quantile(0.05)
    return {"Obs": len(r), "Mean %": r.mean() * 100, "Std %": r.std() * 100, "Skew": stats.skew(r), "Excess kurtosis": stats.kurtosis(r),
            "5% VaR (hist, %)": var5 * 100, "5% CVaR (hist, %)": r[r <= var5].mean() * 100, "Positive periods %": (r > 0).mean() * 100}
dstats = pd.DataFrame({c: dist_stats(RETS[c]) for c in cols_cmp}).T
display(dstats.round(3))
fig, ax = plt.subplots(figsize=(11, 4.5))
for c, colr in ((SEL, "tab:blue"), (BENCH, "tab:orange")):
    if c in RETS:
        sns.histplot(RETS[c].dropna() * 100, bins=80, stat="density", kde=True, alpha=0.35, label=c, color=colr, ax=ax)
ax.set_title("Daily return distribution"); ax.set_xlabel("Daily return (%)"); ax.set_ylabel("Density"); ax.legend()
plt.tight_layout(); plt.show()
''', guard="SEL_OK", why="selected ticker has no price data")
code('''
fig, ax = plt.subplots(1, 3, figsize=(15, 4.5))
for a_, col, ttl in zip(ax, ["Ann. vol %", "Downside vol %", "Max drawdown %"], ["Annualised volatility (%)", "Downside volatility (%)", "Maximum drawdown (%)"]):
    s_ = perf_full[col].astype(float).sort_values()
    a_.barh(s_.index, s_.values, color=["tab:red" if i == SEL else "tab:gray" for i in s_.index]); a_.set_title(ttl)
plt.tight_layout(); plt.show()
''', guard="PRICES_OK and len(TICKERS_OK) >= 1", why="no price data")

# =====================================================================================================
# 12. TREND & ROLLING
# =====================================================================================================
md('''
---
# TASK #12: TREND & ROLLING ANALYSIS
Moving averages (configurable `ma_windows`), rolling returns and rolling volatility. These are **descriptive tools**, not trading instructions: a price
above/below an average describes where it trades relative to its recent history; it does not predict the next move.
''')
code('''
close_sel = aframes[SEL]["Close"]
ma_all = A.moving_averages(close_sel, cfg.ma_windows)
trend_df = pd.concat([close_sel.rename("Close"), ma_all], axis=1).tail(CHART_LOOKBACK_BARS * 2)
PL.plotly_lines(trend_df, f"{SEL} - Close and moving averages {cfg.ma_windows}", "Price (USD)", height=470).show()
display(Markdown("**Where price sits relative to each average (descriptive)**"))
display(A.trend_snapshot(close_sel, cfg.ma_windows).round(2))
''', guard="SEL_OK", why="selected ticker has no price data")
code('''
rr_cols = [c for c in (SEL, BENCH) if c in PRICES]
rr = A.rolling_returns(PRICES[rr_cols], cfg.rolling_return_window) * 100
PL.plotly_lines(rr, f"Rolling {cfg.rolling_return_window}-period return", "Return over window (%)", height=420, dash_cols=[BENCH], hline=0).show()
rv_sel = A.rolling_volatility(RETS[rr_cols], cfg.vol_window, cfg.periods_per_year) * 100
PL.plotly_lines(rv_sel, f"Rolling {cfg.vol_window}-period annualised volatility", "Annualised volatility (%)", height=380, dash_cols=[BENCH]).show()
''', guard="SEL_OK", why="selected ticker has no price data")

# =====================================================================================================
# 13. BENCHMARK
# =====================================================================================================
md('''
---
# TASK #13: BENCHMARK ANALYSIS (S&P 500)
Series are aligned on common dates (inner join) before any comparison. If the benchmark could not be retrieved, this section is skipped and the
failure appears in the Data Freshness table.
''')
code('''
bc = A.benchmark_comparison(PRICES[SEL], PRICES[BENCH], cfg.corr_window, cfg.vol_window, cfg.periods_per_year)
if bc["ok"]:
    summ = pd.Series({"Aligned window": f"{bc['start'].date()} -> {bc['end'].date()}",
                      f"{SEL} cumulative return %": bc["cumulative"]["asset"].iloc[-1] * 100,
                      f"{BENCH} cumulative return %": bc["cumulative"]["bench"].iloc[-1] * 100,
                      "Relative performance % (asset vs benchmark)": bc["relative"].iloc[-1] * 100,
                      "Return correlation": bc["correlation"], "Beta (historical)": bc["beta"],
                      f"{SEL} annualised vol %": bc["vol_asset"] * 100, f"{BENCH} annualised vol %": bc["vol_bench"] * 100}, name="value")
    display(summ.to_frame())
    PL.plotly_lines(bc["cumulative"].rename(columns={"asset": SEL, "bench": BENCH}) * 100, f"Cumulative return: {SEL} vs {BENCH}",
                    "Cumulative return (%)", height=420, dash_cols=[BENCH], hline=0).show()
    PL.plotly_lines((bc["relative"] * 100).to_frame("Relative performance"), f"{SEL} relative to {BENCH} (>0 = outperformed since window start)",
                    "Relative performance (%)", height=330, hline=0).show()
    PL.plotly_lines(bc["rolling_corr"].dropna().to_frame(f"Rolling {cfg.corr_window}-period correlation"),
                    f"Rolling correlation of returns: {SEL} vs {BENCH}", "Correlation", height=330, hline=0).show()
else:
    print("Benchmark comparison unavailable:", bc["reason"])
''', guard="SEL_OK and BENCH_OK", why="selected ticker or benchmark has no price data")

# =====================================================================================================
# 14. CORRELATION
# =====================================================================================================
md('''
---
# TASK #14: CORRELATION ANALYSIS (upgrade of Task #7)
Correlations use **aligned daily returns** (pairwise-complete), never raw price levels. **Correlation is not stable:** it rises in market stress, drifts with
sector rotation and can differ sharply between sub-periods - always check the rolling view.
''')
code('''
corr = A.correlation_matrix(RETS[cols_cmp])
mask = np.triu(np.ones_like(corr, dtype=bool), k=1)
plt.figure(figsize=(9, 7.5))
sns.heatmap(corr, mask=mask, annot=True, fmt=".2f", cmap="RdBu_r", vmin=-1, vmax=1, center=0, linewidths=0.5, cbar_kws={"label": "Pearson correlation of daily returns"})
plt.title("Daily-return correlation matrix (aligned returns)"); plt.show()
pairs = A.high_correlation_pairs(corr, cfg.high_corr_threshold)
display(Markdown(f"**Highly correlated pairs (|corr| >= {cfg.high_corr_threshold})**"))
display(pairs.round(3) if len(pairs) else pd.DataFrame({"result": [f"no pair at or above {cfg.high_corr_threshold}"]}))
if BENCH in corr:
    display(Markdown(f"**Stock-to-benchmark correlation ({BENCH})**"))
    display(corr[BENCH].drop(BENCH).sort_values(ascending=False).round(3).to_frame("corr"))
''', guard="PRICES_OK and len(cols_cmp) >= 2", why="needs at least two series")
code('''
target = BENCH if BENCH_OK else SEL
rc = A.rolling_correlation_to(RETS[cols_cmp], target, cfg.corr_window)
PL.plotly_lines(rc, f"Rolling {cfg.corr_window}-period correlation to {target}", "Correlation", height=470, hline=0).show()
display(rc.describe().loc[["min", "mean", "max", "std"]].round(2))
''', guard="PRICES_OK and len(cols_cmp) >= 2", why="needs at least two series")

# =====================================================================================================
# 15. INSTITUTIONAL ACTIVITY & VOLUME RESEARCH
# =====================================================================================================
md('''
---
# TASK #15: INSTITUTIONAL ACTIVITY & VOLUME RESEARCH
Descriptive price-volume statistics for the selected stock. **Important limitations:** volume cannot reveal who is trading, and none of these indicators
proves institutional buying or selling. Rows below are **unusual activity / elevated participation / price-volume observations requiring further investigation**
(news, filings, index events, options expiry, rebalancing and block trades are all alternative explanations). Volume is **consolidated end-of-day volume** from the data
provider; it excludes some off-exchange detail and is not a real-time tape.
''')
md('''
### A. Relative Volume (RVOL)
`RVOL = Volume_t / mean(Volume over the previous N bars)` (N = `rvol_window`, **the current bar is excluded from its own baseline**). Flag thresholds come from `rvol_thresholds`.
''')
code('''
vdf = aframes[SEL]
rv = V.relative_volume(vdf["Volume"], cfg.rvol_window)
rv["RVOL level"] = V.classify_rvol(rv["RVOL"], cfg.rvol_thresholds)
view = rv.tail(CHART_LOOKBACK_BARS)
from plotly.subplots import make_subplots
fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.5, 0.5], vertical_spacing=0.06,
                    subplot_titles=(f"{SEL} volume vs {cfg.rvol_window}-bar average (prior bars only)", "RVOL with thresholds"))
fig.add_bar(x=view.index, y=view["Volume"], name="Volume", row=1, col=1, marker_line_width=0)
fig.add_scatter(x=view.index, y=view[f"AvgVol{cfg.rvol_window}"], name=f"Avg volume ({cfg.rvol_window})", row=1, col=1, line=dict(width=1.3))
fig.add_scatter(x=view.index, y=view["RVOL"], name="RVOL", row=2, col=1, line=dict(width=1))
for name, lvl in cfg.rvol_thresholds.items():
    fig.add_hline(y=lvl, row=2, col=1, line_dash="dash", line_width=0.8, annotation_text=f"{name} {lvl}x", annotation_position="top left")
fig.update_yaxes(title_text="Volume (shares)", row=1, col=1); fig.update_yaxes(title_text="RVOL (x)", row=2, col=1); fig.update_xaxes(title_text="Date", row=2, col=1)
fig.update_layout(height=620, hovermode="x unified", legend=dict(orientation="h", y=-0.12), margin=dict(t=60))
fig.show()
print("Bars per RVOL level (all history):", rv["RVOL level"].value_counts().to_dict())
''', guard="SEL_OK", why="selected ticker has no price data")
md('''
### B. Price-Volume Analysis
Daily price change vs volume change; high-volume up/down days (RVOL at or above the flag level), and large moves on *relatively low* volume.
''')
code('''
pv = V.price_volume_table(vdf, cfg.rvol_window, cfg.rvol_thresholds, cfg.rvol_flag_level, cfg.large_move_pct, cfg.low_volume_rvol)
anom = V.anomaly_table(pv)
display(Markdown(f"**{len(anom)} unusual price-volume observations** (most recent 25 shown; flag level = {cfg.rvol_flag_level} >= {cfg.rvol_thresholds[cfg.rvol_flag_level]}x, large move >= {cfg.large_move_pct}%)"))
display(anom.tail(25).round(2))
display(anom["Price-volume observation"].value_counts().to_frame("count"))
plot_df = pv.dropna(subset=["RVOL", "Return %"]).tail(CHART_LOOKBACK_BARS * 2)
plot_df = plot_df.assign(Observation=plot_df["Price-volume observation"].replace("", "Unflagged"))
fig = px.scatter(plot_df, x="Return %", y="RVOL", color="Observation", opacity=0.7, hover_data={"Close": ":.2f", "Volume": ":,.0f"},
                 title=f"{SEL}: daily return vs RVOL (unflagged days in grey)", color_discrete_map={"Unflagged": "lightgrey"}, height=480)
fig.update_layout(xaxis_title="Daily return (%)", yaxis_title="RVOL (x)")
fig.show()
''', guard="SEL_OK", why="selected ticker has no price data")
md('''
### C. On-Balance Volume (OBV)
Cumulative volume signed by close-to-close direction. Divergence between OBV and price is a *question to investigate*, not a conclusion.
''')
code('''
obv = V.on_balance_volume(vdf["Close"], vdf["Volume"])
PL.dual_axis(vdf["Close"].tail(CHART_LOOKBACK_BARS * 2), f"{SEL} close (USD)", obv.tail(CHART_LOOKBACK_BARS * 2), "OBV (shares)", f"{SEL}: price and On-Balance Volume").show()
''', guard="SEL_OK", why="selected ticker has no price data")
md('''
### D. Accumulation/Distribution Line
`CLV = ((C-L)-(H-C))/(H-L)`; flow = CLV x volume; ADL = cumulative flow. **Zero-range candles (H = L) or missing OHLC give CLV = NaN and contribute 0 flow** (counted below so the
treatment is visible, not hidden).
''')
code('''
ad = V.accumulation_distribution(vdf)
print(f"Zero-range / missing-OHLC bars contributing 0 flow: {int(ad['ZeroRangeOrMissing'].sum())} of {len(ad)}")
PL.dual_axis(vdf["Close"].tail(CHART_LOOKBACK_BARS * 2), f"{SEL} close (USD)", ad["ADL"].tail(CHART_LOOKBACK_BARS * 2), "Accumulation/Distribution Line", f"{SEL}: price and A/D Line").show()
''', guard="SEL_OK", why="selected ticker has no price data")
md('### E. Chaikin Money Flow (CMF)\n`CMF = sum(flow, N) / sum(volume, N)`, N = `cmf_window` (default 20), bounded in [-1, 1].')
code('''
cmf = V.chaikin_money_flow(vdf, cfg.cmf_window)
fig, ax = plt.subplots(figsize=(13, 4))
c_ = cmf.tail(CHART_LOOKBACK_BARS * 2)
ax.fill_between(c_.index, c_, 0, where=c_ >= 0, alpha=0.5, color="tab:green", label="CMF >= 0"); ax.fill_between(c_.index, c_, 0, where=c_ < 0, alpha=0.5, color="tab:red", label="CMF < 0")
ax.axhline(0, color="k", lw=0.7); ax.set_title(f"{SEL}: Chaikin Money Flow ({cfg.cmf_window})"); ax.set_xlabel("Date"); ax.set_ylabel("CMF"); ax.legend(frameon=False)
plt.tight_layout(); plt.show()
''', guard="SEL_OK", why="selected ticker has no price data")
md('### F. Volume anomaly summary')
code('''
vsum = V.volume_summary(pv, obv, cmf, vdf["Close"], cfg.rvol_flag_level, cfg.rvol_thresholds)
display(vsum)
rows = {}
for t in TICKERS_OK:
    d_ = aframes[t]
    p_ = V.price_volume_table(d_, cfg.rvol_window, cfg.rvol_thresholds, cfg.rvol_flag_level, cfg.large_move_pct, cfg.low_volume_rvol)
    flagged_ = p_[p_["RVOL"] >= cfg.rvol_thresholds[cfg.rvol_flag_level]]
    rows[t] = {"Latest RVOL": p_["RVOL"].dropna().iloc[-1] if p_["RVOL"].notna().any() else np.nan,
               "Latest bar": p_.index[-1].date(), "Flagged bars (last 60)": int((flagged_.index >= p_.index[-60:][0]).sum()) if len(p_) >= 60 else np.nan,
               "Flagged bars (all)": len(flagged_), "Latest CMF": V.chaikin_money_flow(d_, cfg.cmf_window).dropna().iloc[-1] if len(d_) > cfg.cmf_window else np.nan}
display(Markdown("**Universe snapshot - unusual-volume observations to investigate (not signals)**"))
display(pd.DataFrame(rows).T.round(3))
''', guard="SEL_OK", why="selected ticker has no price data")

# =====================================================================================================
# 16. FUNDAMENTALS
# =====================================================================================================
md('''
---
# TASK #16: COMPANY FUNDAMENTALS
Source: **SEC EDGAR XBRL (official filings)**. Needs `SEC_USER_AGENT` ("Your Name you@example.com") - without it this section is skipped and the freshness table says why.
Fiscal Q4 and cash-flow quarters are not reported discretely in filings; they are **derived** (FY minus 9M YTD, or YTD differences) and flagged. Derived EPS is approximate.
Non-US filers (20-F/40-F) and unusual XBRL tags may be only partially available: missing items are listed, never filled.
''')
code('''
res = fund[SEL]
tbl = res["table"]
lq, pq, pyq, lfy = (tbl.attrs.get(k) for k in ("latest_q", "previous_q", "prior_year_q", "latest_fy"))
print(f"{res['name']} (CIK {res['cik']}) | latest quarter {lq.date()} | previous {pq.date() if pq is not None else 'n/a'} | prior-year quarter {pyq.date() if pyq is not None else 'n/a'} | latest FY end {lfy.date() if lfy is not None else 'n/a'}")
ratio_rows = {"EPS (diluted)", "Gross margin %", "Operating margin %", "Net margin %", "Debt-to-equity"}
disp = tbl.copy()
money = [m for m in disp.index if m not in ratio_rows]
val_cols = ["Latest Q", "Previous Q", "Prior-year Q", "Latest FY", "Previous FY"]
disp.loc[money, val_cols] = disp.loc[money, val_cols].astype(float) / 1e9
display(Markdown("**Quarterly & annual comparison** (USD billions, except EPS in USD and ratios/margins)"))
display(disp.round(2))
display(Markdown("**Reporting period, publication (filing) date and source for each report**"))
display(res["metadata"])
print("Metrics unavailable from filings:", res["parsed"]["missing"] or "none")
''', guard="FUND_OK", why="fundamentals not retrieved (check SEC_USER_AGENT / network)")
code('''
q = F.add_derived(res["parsed"]["quarterly"]).tail(12)
fig = make_subplots(specs=[[{"secondary_y": True}]])
fig.add_bar(x=q.index, y=q["Revenue"] / 1e9, name="Revenue (USD bn)", secondary_y=False)
for m, nm in (("Gross margin %", "Gross margin %"), ("Operating margin %", "Operating margin %"), ("Net margin %", "Net margin %")):
    fig.add_scatter(x=q.index, y=q[m], name=nm, mode="lines+markers", secondary_y=True)
fig.update_layout(title=f"{SEL}: quarterly revenue and margins (derived quarters included)", height=430, legend=dict(orientation="h", y=-0.2))
fig.update_yaxes(title_text="Revenue (USD bn)", secondary_y=False); fig.update_yaxes(title_text="Margin (%)", secondary_y=True); fig.update_xaxes(title_text="Fiscal quarter end")
fig.show()
fig = go.Figure()
for m in ("Operating cash flow", "Free cash flow"):
    fig.add_bar(x=q.index, y=q[m] / 1e9, name=m)
fig.update_layout(barmode="group", title=f"{SEL}: operating cash flow and free cash flow (OCF - capex)", xaxis_title="Fiscal quarter end", yaxis_title="USD bn", height=380)
fig.show()
display(Markdown("**Annual results** (USD billions, except EPS)"))
a_ = F.add_derived(res["parsed"]["annual"], True).tail(6).copy()
for c in a_.columns:
    if c not in ratio_rows:
        a_[c] = a_[c] / 1e9
display(a_.T.round(2))
''', guard="FUND_OK", why="fundamentals not retrieved")

# =====================================================================================================
# 17. VALUATION
# =====================================================================================================
md('''
---
# TASK #17: VALUATION ANALYSIS
**Sourced data** (SEC financials, price) and **your assumptions** (DCF inputs in the configuration cell) are shown in separate tables. A DCF value is a model output under
stated assumptions - **not** a forecast of the future market price. Forward P/E needs third-party analyst estimates; if none was retrievable it is reported unavailable.
Market cap uses shares outstanding from the latest filing cover page. Valuation uses the unadjusted close.
''')
code('''
price_sel = float(aframes[SEL]["Close"].dropna().iloc[-1]); price_date = aframes[SEL]["Close"].dropna().index[-1].date()
vm = VAL.valuation_metrics(price_sel, price_date, res, extras.get("forward_eps"))
display(vm)
hp = VAL.historical_pe(aframes[SEL]["Close"], res)
if len(hp) > 2:
    PL.plotly_lines(hp.to_frame(), f"{SEL}: P/E (TTM) at each filing date - historical valuation", "P/E (x)", height=360).show()
    print(f"Historical P/E range {hp.min():.1f}-{hp.max():.1f}, median {hp.median():.1f}; current TTM P/E "
          f"{vm.loc['P/E (TTM)', 'Value'] if pd.notna(vm.loc['P/E (TTM)', 'Value']) else float('nan'):.1f}. (SEC EPS is as originally filed; stock splits can distort older points.)")
''', guard="FUND_OK and SEL_OK", why="fundamentals or prices not available")
code('''
last_px = {t: float(aframes[t]["Close"].dropna().iloc[-1]) for t in fund if t in aframes}
display(Markdown("**Peer-set comparison** - peers are the tickers YOU configured, not an industry classification; no industry average is implied."))
display(VAL.peer_table(fund, last_px))
''', guard="FUND_OK and SEL_OK", why="fundamentals or prices not available")
code('''
dcf = VAL.run_dcf(res, price_sel, cfg.dcf)
if dcf["ok"]:
    display(Markdown("**SOURCED inputs**")); display((dcf["sourced"] / 1).round(2))
    display(Markdown("**YOUR assumptions** (edit in the configuration cell)")); display(dcf["assumed"])
    display(Markdown(f"**Scenario results** (per-share intrinsic value under each growth assumption; current price {price_sel:,.2f})"))
    display(dcf["scenarios"].round(3))
    plt.figure(figsize=(8, 4.5))
    sns.heatmap(dcf["sensitivity"].astype(float), annot=True, fmt=".0f", cmap="viridis", cbar_kws={"label": "Intrinsic value / share (USD)"})
    plt.title(f"DCF sensitivity ({dcf['sensitivity_scenario']} growth): discount rate vs terminal growth\\nmodel output under assumptions - not a price forecast")
    plt.show()
    if dcf["note"]:
        print(dcf["note"])
else:
    print("DCF not computed:", dcf["reason"])
''', guard="FUND_OK and SEL_OK", why="fundamentals or prices not available")

# =====================================================================================================
# 18. MACRO
# =====================================================================================================
md('''
---
# TASK #18: MARKET & MACROECONOMIC CONTEXT
Source: **FRED** (public CSV; set `FRED_API_KEY` to also record vendor update timestamps). Values are the latest *available* observations - monthly series are published
with a lag and may be revised. Observation date is the period the value refers to, not the release date. Unavailable indicators are shown as such.
''')
code('''
msum = M.macro_summary(macro, cfg, monitor, PRICES[BENCH] if BENCH_OK else None)
display(msum)
''', guard="MACRO_OK or BENCH_OK", why="no macro or benchmark data")
code('''
def mser(i): return macro.get(i, pd.Series(dtype=float))
panels = {
    "Inflation (YoY %)": {"CPI": M.yoy_change(mser("CPIAUCSL")), "PCE": M.yoy_change(mser("PCEPI"))},
    "Policy & Treasury yields (%)": {"Fed funds": mser("FEDFUNDS"), "2Y": mser("DGS2"), "10Y": mser("DGS10")},
    "10Y minus 2Y spread (pp)": {"10Y-2Y": (mser("DGS10") - mser("DGS2")).dropna()},
    "Unemployment rate (%)": {"UNRATE": mser("UNRATE")},
    "Nonfarm payrolls: monthly change (thousands)": {"PAYEMS chg": mser("PAYEMS").diff()},
    "Real GDP growth (annualised QoQ %)": {"GDP": ((mser("GDPC1") / mser("GDPC1").shift(1)) ** 4 - 1) * 100},
    "VIX": {"VIX": mser("VIXCLS")},
}
if BENCH_OK:
    panels["S&P 500 (benchmark series)"] = {BENCH: PRICES[BENCH].dropna()}
fig = make_subplots(rows=4, cols=2, subplot_titles=list(panels), vertical_spacing=0.09)
for k, (title, series) in enumerate(panels.items()):
    r_, c_ = divmod(k, 2)
    for nm, s_ in series.items():
        s_ = s_.dropna()
        if len(s_):
            s_ = s_[s_.index >= pd.Timestamp(cfg.start_date)]
            fig.add_scatter(x=s_.index, y=s_.values, name=nm, mode="lines", line=dict(width=1.1), row=r_ + 1, col=c_ + 1, legendgroup=title)
fig.update_layout(height=1050, width=1150, title="Macro dashboard (source: FRED / price provider)", legend=dict(orientation="h", y=-0.05), margin=dict(t=90))
fig.show()
''', guard="MACRO_OK", why="no macro series retrieved")

# =====================================================================================================
# 19. NEWS & EVENTS
# =====================================================================================================
md('''
---
# TASK #19: NEWS & EVENT MONITORING
Two kinds of events are kept apart by the **Status** column: *Verified (official filing)* rows come from SEC EDGAR (primary source); third-party headlines are
*Unverified* until you confirm them against the company IR page / filing. Category tags are keyword heuristics for triage only. The "Financial context" column shows the return of the **first session in which the market could react**
(SEC filings use the exact acceptance time: after-close releases map to the NEXT session; date-only events show both same-day and next-session) - **descriptive, not proof of causation**.

**Manual workflow when automated news is unavailable or insufficient:** copy `config/news_import_template.csv` to `config/news_import.csv`, add rows (Date, Ticker, Source, Category,
Headline, Summary, Link), set Status to `Verified (primary source)` only after checking the original document, then re-run the acquisition cells.
''')
code('''
events_all = E.consolidate_events(sec_events, news, manual_events)
closes = pd.DataFrame({t: aframes[t]["Close"] for t in aframes}) if PRICES_OK else pd.DataFrame()
events_ctx = E.attach_price_context(events_all, closes) if len(events_all) and len(closes) else events_all
if len(events_ctx):
    display(Markdown(f"**{len(events_ctx)} events** | verified filings: {int(events_ctx['Status'].astype(str).str.startswith('Verified').sum())} | unverified headlines: {int(events_ctx['Status'].astype(str).str.startswith('Unverified').sum())}"))
    display(events_ctx[["Date", "Ticker", "Category", "Headline", "Status", "Source", "Financial context"]].head(30))
    display(events_ctx["Category"].value_counts().to_frame("count"))
else:
    print("No events retrieved - use the manual CSV workflow described above (failures are listed in the Data Freshness table).")
''')
code('''
display(Markdown("**Additional third-party datasets (unofficial; may be incomplete - verify with primary sources)**"))
for key, label in (("earnings_dates", "Earnings calendar / recent EPS vs estimate"), ("institutional_holders", "Institutional holders (13F-derived; lags up to ~45 days after quarter-end)"),
                   ("analyst_recommendations", "Analyst recommendation trend (third-party consensus)")):
    d_ = extras.get(key)
    display(Markdown(f"*{label}*"))
    display(d_.head(10) if d_ is not None else pd.DataFrame({"status": ["UNAVAILABLE - source failed or returned nothing (see Data Freshness table)"]}))
''')

# =====================================================================================================
# 20. CFD CONTEXT
# =====================================================================================================
md('''
---
# TASK #20: CFD RESEARCH CONTEXT
An **informational checklist** for contract details you verify manually with Deriv. Nothing here is fetched from, or sent to, a broker; there is no order logic anywhere in this project,
and no leverage or position-size suggestions are produced. Do not assume values carry over between instruments.
''')
code('''
for n in C.GENERAL_NOTES:
    print("-", n)
tpl_path = C.save_cfd_template("config/cfd_context_template.csv", cfg.tickers)      # never overwrites an existing file
print("\\nBlank template (all tickers):", tpl_path, "| copy to", CFD_CONTEXT_PATH, "and fill in from the Deriv contract specification.")
cfd_ctx = C.load_cfd_context(CFD_CONTEXT_PATH, SEL)
display(cfd_ctx)
print(f"{int((cfd_ctx['Status'].str.startswith('NOT')).sum())} of {len(cfd_ctx)} fields NOT VERIFIED for {SEL}")
''')

# =====================================================================================================
# 21. JOURNAL
# =====================================================================================================
md('''
---
# TASK #21: RESEARCH JOURNAL
Entries are **append-only** (a duplicate `entry_id` is refused) so you cannot quietly rewrite a past conclusion. Write the invalidation conditions *before* the outcome is known;
`evaluate_entries` later reports forward returns (5/20/60 bars) versus the benchmark, showing `pending` until the horizon has elapsed. Auto-filled fields come from this run's numbers.
Template CSV: `config/research_journal_template.csv`.
''')
code('''
SAVE_JOURNAL_ENTRY = False      # set True (once!) after filling the fields below to append this entry to the CSV
def _safe(f, default="n/a"):
    try: return f()
    except Exception: return default
auto_quant = _safe(lambda: f"CAGR {perf_full.loc[SEL, 'CAGR %']:.1f}%, ann. vol {perf_full.loc[SEL, 'Ann. vol %']:.1f}%, max DD {perf_full.loc[SEL, 'Max drawdown %']:.1f}%; "
                           f"latest RVOL {pv['RVOL'].dropna().iloc[-1]:.2f}, CMF {cmf.dropna().iloc[-1]:+.2f}; corr to {BENCH} {bc['correlation']:.2f}")
auto_fund = _safe(lambda: f"latest quarter {lq.date()}: revenue YoY {tbl.loc['Revenue', 'YoY %']:+.1f}%, op margin {tbl.loc['Operating margin %', 'Latest Q']:.1f}%")
auto_val = _safe(lambda: f"P/E {vm.loc['P/E (TTM)', 'Value']:.1f}, EV/EBITDA {vm.loc['EV/EBITDA (TTM)', 'Value']:.1f}")
entry = J.new_entry(
    SEL,
    market_context=_safe(lambda: msum.dropna(subset=["Latest value"]).head(4)[["Indicator", "Latest value"]].to_string(index=False)),
    quantitative_findings=auto_quant, fundamental_findings=auto_fund, valuation_findings=auto_val,
    news_events=_safe(lambda: "; ".join(events_ctx["Headline"].head(3))),
    bullish_evidence="", bearish_evidence="", risks="", contradictory_evidence="", unresolved_questions="",
    research_conclusion="", invalidation_conditions="",
    price_at_entry=_safe(lambda: round(float(aframes[SEL]["Close"].dropna().iloc[-1]), 2), ""),
    benchmark_at_entry=_safe(lambda: round(float(PRICES[BENCH].dropna().iloc[-1]), 2), ""),
)
display(entry.T.rename(columns={0: "entry (edit fields above, then set SAVE_JOURNAL_ENTRY = True)"}))
if SAVE_JOURNAL_ENTRY:
    print("Saved to", J.append_entry(entry, JOURNAL_PATH))
journal = J.load_journal(JOURNAL_PATH)
if len(journal) and PRICES_OK:
    display(Markdown("**Evaluation of past entries (forward returns vs benchmark; 'pending' until the horizon has elapsed)**"))
    display(J.evaluate_entries(journal, PRICES, PRICES[BENCH] if BENCH_OK else None))
else:
    print(f"No journal entries yet at {JOURNAL_PATH}")
''')

# =====================================================================================================
# 22. FINAL DASHBOARD
# =====================================================================================================
md('''
---
# TASK #22: FINAL RESEARCH DASHBOARD
One consolidated, **descriptive** view. It contains no trading decision, buy/sell signal or leverage suggestion. "unavailable" means the data could not be sourced - it is never zero.
''')
code('''
d = {}
def g(f):
    try: return f()
    except Exception: return None

if SEL_OK:
    sel_close = aframes[SEL]["Close"].dropna()
    d.update(price=float(sel_close.iloc[-1]), price_date=sel_close.index[-1].date(), price_series=price_basis[SEL])
    d["delay_class"] = next((r.delay_class for r in monitor.records if r.dataset == f"Prices: {cfg.selected_ticker}"), "unavailable")
    pf = A.performance_table(PRICES[[SEL]], cfg.periods_per_year, cfg.risk_free_rate).loc[SEL]
    d.update(total_return=pf["Total return %"], cagr=pf["CAGR %"], vol=pf["Ann. vol %"], mdd=pf["Max drawdown %"])
    d["rolling_vol"] = g(lambda: float(A.rolling_volatility(RETS[SEL], cfg.vol_window, cfg.periods_per_year).dropna().iloc[-1] * 100))
    if BENCH_OK:
        b_ = A.benchmark_comparison(PRICES[SEL], PRICES[BENCH], cfg.corr_window, cfg.vol_window, cfg.periods_per_year)
        if b_["ok"]:
            d.update(bench_return=b_["cumulative"]["bench"].iloc[-1] * 100, bench_corr=b_["correlation"])
    vd = aframes[SEL]
    pv_ = V.price_volume_table(vd, cfg.rvol_window, cfg.rvol_thresholds, cfg.rvol_flag_level, cfg.large_move_pct, cfg.low_volume_rvol)
    obv_, cmf_ = V.on_balance_volume(vd["Close"], vd["Volume"]), V.chaikin_money_flow(vd, cfg.cmf_window)
    rl = pv_["RVOL"].dropna()
    thr = cfg.rvol_thresholds[cfg.rvol_flag_level]
    d.update(rvol=float(rl.iloc[-1]) if len(rl) else None, rvol_date=rl.index[-1].date() if len(rl) else None,
             rvol_recent_count=int((pv_["RVOL"].iloc[-60:] >= thr).sum()),
             obv_change=g(lambda: float(obv_.iloc[-1] - obv_.iloc[-21])), cmf=g(lambda: float(cmf_.dropna().iloc[-1])))
if FUND_OK:
    t_ = fund[SEL]["table"]
    d.update(fin_period=str(t_.attrs["latest_q"].date()), fin_filed=str(fund[SEL]["metadata"].query("`Period type` == 'Quarter'")["Filed (publication) date"].iloc[-1]),
             rev_yoy=g(lambda: float(t_.loc["Revenue", "YoY %"])), eps=g(lambda: float(t_.loc["EPS (diluted)", "Latest Q"])),
             fcf_ttm_bn=g(lambda: float(fund[SEL]["ttm"]["Free cash flow"].dropna().iloc[-1] / 1e9)),
             debt_bn=g(lambda: float(t_.loc["Total debt", "Latest Q"] / 1e9)), de=g(lambda: float(t_.loc["Debt-to-equity", "Latest Q"])))
    if SEL_OK:
        vm_ = VAL.valuation_metrics(d["price"], d["price_date"], fund[SEL], extras.get("forward_eps"))
        d.update(pe=g(lambda: float(vm_.loc["P/E (TTM)", "Value"])), ev_ebitda=g(lambda: float(vm_.loc["EV/EBITDA (TTM)", "Value"])),
                 fcf_yield=g(lambda: float(vm_.loc["Free cash flow yield (TTM)", "Value"])))
if len(sec_events):
    r_ = sec_events.sort_values("Date").iloc[-1]; d["last_filing"] = f"{r_['Date'].date()} - {r_['Headline']} [verified]"
if len(news):
    n_ = news.iloc[0]; d["last_headline"] = f"{pd.to_datetime(n_['Date']).date()} - {n_['Headline']} [UNVERIFIED]"
def mlast(i): 
    s_ = macro.get(i); return None if s_ is None or s_.dropna().empty else (s_.dropna().iloc[-1], s_.dropna().index[-1].date())
parts = []
cpi = macro.get("CPIAUCSL"); 
if cpi is not None and len(cpi) > 13: parts.append(f"CPI YoY {M.yoy_change(cpi).dropna().iloc[-1]:.1f}% ({cpi.index[-1].date()})")
for i, nm in (("FEDFUNDS", "Fed funds"), ("DGS10", "10Y"), ("UNRATE", "Unemployment"), ("VIXCLS", "VIX")):
    v_ = mlast(i)
    if v_: parts.append(f"{nm} {v_[0]:.2f} ({v_[1]})")
d["macro_line"] = "; ".join(parts) if parts else "unavailable"
ft = monitor.table()
d["freshness"] = (f"{(ft.quality_status == 'OK').sum()} OK / {(ft.quality_status == 'WARN').sum()} WARN / {(ft.quality_status == 'FAIL').sum()} FAIL of {len(ft)} datasets; "
                  "all market data is end-of-day/delayed, not real-time") if len(ft) else "unavailable"
d["quality"] = QUALITY_STATUS
dash = D.dashboard_summary(SEL, d)
display(Markdown(f"### {SEL} - research dashboard  |  generated {pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M} UTC"))
display(dash)
print(D.DISCLAIMER)
''')
code('''
fig_dash = D.dashboard_figure(SEL, PRICES[SEL], PRICES[BENCH] if BENCH_OK else None, pv_, obv_, cmf_,
                              A.rolling_volatility(RETS[SEL], cfg.vol_window, cfg.periods_per_year).dropna(),
                              A.drawdown_series(PRICES[SEL]), cfg.rvol_thresholds[cfg.rvol_flag_level])
fig_dash.show()
''', guard="SEL_OK", why="selected ticker has no price data")
code('''
# Concise, DESCRIPTIVE observations generated from the numbers above (not recommendations)
obs = []
if SEL_OK:
    c_ = aframes[SEL]["Close"].dropna()
    for w in cfg.ma_windows:
        if len(c_) >= w:
            obs.append(f"Close is {(c_.iloc[-1] / c_.rolling(w).mean().iloc[-1] - 1) * 100:+.1f}% versus its {w}-period average.")
    obs.append(f"Annualised volatility over the full window is {d['vol']:.1f}%; the latest rolling {cfg.vol_window}-period reading is {d['rolling_vol']:.1f}%." if d.get("rolling_vol") else "Rolling volatility unavailable.")
    obs.append(f"Maximum historical drawdown was {d['mdd']:.1f}% (history only; future drawdowns can be larger).")
    if d.get("rvol") is not None:
        obs.append(f"Latest RVOL {d['rvol']:.2f}x ({d['rvol_date']}); {d['rvol_recent_count']} bar(s) at/above the flag level in the last 60 - unusual activity to investigate, not a conclusion about who traded.")
if d.get("bench_corr") is not None:
    obs.append(f"Return correlation to {BENCH}: {d['bench_corr']:.2f}; benchmark total return over the aligned window {d['bench_return']:+.1f}% vs {SEL} {d['total_return']:+.1f}% (full history).")
if FUND_OK and d.get("rev_yoy") is not None:
    obs.append(f"Latest reported quarter {d['fin_period']} (filed {d['fin_filed']}): revenue {d['rev_yoy']:+.1f}% YoY.")
if not FUND_OK: obs.append("Fundamentals unavailable this run - verify with company filings manually.")
obs.append(f"Price-data quality: {QUALITY_STATUS}. Data freshness: {d['freshness']}.")
display(Markdown("**Interpretation (descriptive only)**\\n\\n" + "\\n".join(f"- {o}" for o in obs)))
''')
md('''
---
# TASK #23: SAVE REPORT ARTEFACTS & REPRODUCIBILITY LOG
Writes timestamped copies (never overwriting earlier reports) of the dashboard summary, freshness table, data-quality report and the (secret-free) configuration to `data/reports/`.
''')
code('''
import json, platform, importlib.metadata as md_
stamp = pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%SZ")
rep = cfg.path("reports"); rep.mkdir(parents=True, exist_ok=True)
dash.to_csv(rep / f"dashboard_{SEL}_{stamp}.csv")
ft.to_csv(rep / f"data_freshness_{stamp}.csv", index=False)
if len(qsummary): qsummary.to_csv(rep / f"data_quality_{stamp}.csv")
cfg_dump = {k: v for k, v in vars(cfg).items() if k not in ("fred_api_key", "sec_user_agent", "alpha_vantage_key")}
cfg_dump["secrets_status"] = cfg.secrets_status()
(rep / f"config_{stamp}.json").write_text(json.dumps(cfg_dump, indent=2, default=str))
if SEL_OK:
    fig_dash.write_html(str(rep / f"dashboard_{SEL}_{stamp}.html"), include_plotlyjs="cdn")
env = {p: md_.version(p) for p in ("pandas", "numpy", "matplotlib", "plotly", "seaborn", "scipy", "yfinance", "requests") if p in {d_.metadata["Name"].lower() for d_ in md_.distributions()}}
print("Saved to", rep, "| python", platform.python_version(), "|", env)
print("Raw-download manifest:", store.manifest_path, f"({len(store.manifest())} retrievals logged)")
''')
md('''
---
### Component status & what needs credentials or manual input
| Component | Source | Needs | Manual fallback |
|---|---|---|---|
| Prices (OHLCV, Adj Close) | Yahoo via `yfinance` -> Stooq (no Adj Close) | nothing | CSV via `LEGACY_CSV_PATH` |
| Fundamentals, filings, 8-K events | SEC EDGAR | `SEC_USER_AGENT` | read filings on sec.gov |
| Macro | FRED | none (API key optional: adds vendor timestamps) | fred.stlouisfed.org |
| Headlines, earnings dates, 13F holders, analyst data | Yahoo via `yfinance` (unofficial) | nothing; may fail | `config/news_import.csv` |
| Forward P/E | third-party consensus | may be unavailable | enter your own estimate in the journal |
| CFD contract details | **you** (Deriv) | manual | `config/cfd_context.csv` |
''')

# =====================================================================================================
# Market Structure & Forward-Looking Context: same idempotent upgrade used by tools/add_market_structure.py
import os as _os
sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
from ms_cells import apply_upgrade
print("market-structure upgrade:", apply_upgrade(cells))
nb = nbformat.v4.new_notebook(cells=cells)
nb.metadata = {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
               "language_info": {"name": "python"},
               "upgrade_info": {"source_notebook": "Finance 101 - Stocks Data Analysis and Visualization - Skeleton.ipynb",
                                "original_cells": len(O), "note": "Original left untouched; this is an upgraded copy."}}
nbformat.validate(nb)
nbformat.write(nb, DST)
print("written", DST, "cells:", len(nb.cells))
