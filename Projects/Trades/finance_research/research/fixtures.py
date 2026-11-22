"""SYNTHETIC TEST FIXTURES - NOT MARKET DATA.

Used only to exercise the pipeline when real sources are unreachable (RESEARCH_OFFLINE_FIXTURES=1 or
cfg.offline_fixtures=True) and by the unit tests. Every dataset produced here is labelled SYNTHETIC in the
freshness table. Never use these numbers for research.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import ResearchConfig

LABEL = "SYNTHETIC TEST FIXTURE (not market data)"


def synthetic_prices(symbol: str, start="2015-01-01", end=None, seed=None, is_index=False) -> pd.DataFrame:
    end = end or pd.Timestamp.now().normalize()
    idx = pd.bdate_range(start, end)
    rng = np.random.default_rng(abs(hash(symbol)) % (2**32) if seed is None else seed)
    mkt = np.random.default_rng(7).normal(0.0004, 0.010, len(idx))          # shared "market" factor
    beta = 1.0 if is_index else rng.uniform(0.6, 1.4)
    idio = 0 if is_index else rng.normal(0, rng.uniform(0.008, 0.018), len(idx))
    ret = beta * mkt + idio
    close = 100 * np.exp(np.cumsum(ret))
    open_ = np.r_[close[0], close[:-1]] * (1 + rng.normal(0, 0.002, len(idx)))
    hi = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.004, len(idx))))
    lo = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.004, len(idx))))
    vol = rng.lognormal(15, 0.35, len(idx))
    spikes = rng.choice(len(idx), size=max(5, len(idx) // 150), replace=False)
    vol[spikes] *= rng.uniform(2.5, 5, len(spikes))
    df = pd.DataFrame({"Open": open_, "High": hi, "Low": lo, "Close": close, "Adj Close": close * 0.98, "Volume": vol.round()}, index=idx)
    df.index.name = "Date"
    # one deliberate zero-range candle to exercise safe handling
    k = len(idx) // 2
    df.iloc[k, df.columns.get_loc("High")] = df.iloc[k]["Close"]
    df.iloc[k, df.columns.get_loc("Low")] = df.iloc[k]["Close"]
    df.iloc[k, df.columns.get_loc("Open")] = df.iloc[k]["Close"]
    return df


def fixture_price_provider(symbol: str, cfg: ResearchConfig) -> pd.DataFrame:
    df = synthetic_prices(symbol, cfg.start_date, cfg.end_date, is_index=symbol.startswith("^"))
    return df


def fixture_providers() -> dict:
    return {"yahoo": fixture_price_provider, "stooq": fixture_price_provider}


def fixture_fred(series_id: str, cfg: ResearchConfig):
    daily = series_id in ("DGS2", "DGS10", "VIXCLS")
    idx = pd.bdate_range("2018-01-01", pd.Timestamp.now().normalize()) if daily else pd.date_range("2008-01-01", pd.Timestamp.now().normalize(), freq="MS")
    rng = np.random.default_rng(abs(hash(series_id)) % (2**32))
    base = {"CPIAUCSL": 250, "PCEPI": 110, "FEDFUNDS": 2, "DGS2": 2, "DGS10": 2.5, "UNRATE": 5, "PAYEMS": 140000, "GDPC1": 20000, "VIXCLS": 18}[series_id]
    s = pd.Series(base * (1 + np.cumsum(rng.normal(0.001, 0.004, len(idx)))), index=idx, name=series_id)
    return s, {"release_note": LABEL, "last_updated": None}


def synthetic_companyfacts(fy_end_month=9, years=5, base_rev=90e9, ytd_income=True) -> dict:
    """XBRL-shaped companyfacts: 3M facts for Q1-Q3 (income stmt), YTD facts for cash flow, FY facts, instants."""
    def f(start, end, val, form, filed, accn, fy=None, fp=None):
        return {"start": start, "end": end, "val": val, "form": form, "filed": filed, "accn": accn, "fy": fy, "fp": fp}
    last_year = pd.Timestamp.now().year - 1
    rev_u, ni_u, ocf_u, cap_u, eps_u, gp_u, oi_u, da_u = [], [], [], [], [], [], [], []
    cash_u, ltd_u, std_u, eq_u, as_u, li_u = [], [], [], [], [], []
    k = 0
    for y in range(last_year - years + 1, last_year + 1):
        fs = pd.Timestamp(year=y - 1, month=fy_end_month, day=30) + pd.Timedelta(days=1)
        qends = [fs + pd.DateOffset(months=3 * i) - pd.Timedelta(days=1) for i in (1, 2, 3, 4)]
        g = 1 + 0.07 * (y - (last_year - years))
        qrev = [base_rev / 4 * g * (1 + 0.02 * ((i % 2) - 0.5)) for i in range(4)]
        acc = lambda n: f"0000000000-{y % 100:02d}-{n:06d}"
        cum_ocf, cum_cap = 0, 0
        for i in range(4):
            end, start = qends[i], fs
            filed = (end + pd.Timedelta(days=30 if i < 3 else 45)).strftime("%Y-%m-%d")
            form = "10-Q" if i < 3 else "10-K"
            e, s_ = end.strftime("%Y-%m-%d"), start.strftime("%Y-%m-%d")
            qs = (end - pd.DateOffset(months=3) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
            ni_q, gp_q, oi_q = qrev[i] * 0.25, qrev[i] * 0.42, qrev[i] * 0.30
            if i < 3:   # discrete 3M for income statement; Q4 NOT reported discretely
                for lst, v in ((rev_u, qrev[i]), (ni_u, ni_q), (gp_u, gp_q), (oi_u, oi_q), (eps_u, ni_q / 16e9), (da_u, qrev[i] * 0.03)):
                    lst.append(f(qs, e, v, form, filed, acc(i)))
            if 0 < i < 3 and ytd_income:   # real 10-Qs also report 6M / 9M year-to-date income-statement facts
                n_q = i + 1
                for lst, frac in ((rev_u, 1.0), (ni_u, 0.25), (gp_u, 0.42), (oi_u, 0.30), (eps_u, 0.25 / 16e9), (da_u, 0.03)):
                    lst.append(f(s_, e, sum(qrev[:n_q]) * frac, form, filed, acc(i)))
            cum_ocf += qrev[i] * 0.32
            cum_cap += qrev[i] * 0.05
            if i < 3 or True:  # cash flow is YTD in filings
                ocf_u.append(f(s_, e, cum_ocf, form, filed, acc(i)))
                cap_u.append(f(s_, e, cum_cap, form, filed, acc(i)))
            if i == 3:  # fiscal-year facts
                for lst, v in ((rev_u, sum(qrev)), (ni_u, sum(qrev) * 0.25), (gp_u, sum(qrev) * 0.42), (oi_u, sum(qrev) * 0.30),
                               (eps_u, sum(qrev) * 0.25 / 16e9), (da_u, sum(qrev) * 0.03)):
                    lst.append(f(s_, e, v, form, filed, acc(i)))
            for lst, v in ((cash_u, 30e9 + 1e9 * k), (ltd_u, 90e9), (std_u, 10e9), (eq_u, 60e9 + 2e9 * k), (as_u, 350e9), (li_u, 280e9)):
                lst.append({"end": e, "val": v, "form": form, "filed": filed, "accn": acc(i)})
            k += 1
    U = lambda lst, u="USD": {"units": {u: lst}}
    gaap = {"Revenues": U(rev_u), "NetIncomeLoss": U(ni_u), "GrossProfit": U(gp_u), "OperatingIncomeLoss": U(oi_u),
            "EarningsPerShareDiluted": U(eps_u, "USD/shares"), "NetCashProvidedByUsedInOperatingActivities": U(ocf_u),
            "PaymentsToAcquirePropertyPlantAndEquipment": U(cap_u), "DepreciationDepletionAndAmortization": U(da_u),
            "CashAndCashEquivalentsAtCarryingValue": U(cash_u), "LongTermDebtNoncurrent": U(ltd_u), "CommercialPaper": U(std_u),
            "StockholdersEquity": U(eq_u), "Assets": U(as_u), "Liabilities": U(li_u)}
    return {"cik": 1, "entityName": "SYNTHETIC CO", "facts": {"us-gaap": gaap, "dei": {"EntityCommonStockSharesOutstanding": {
        "units": {"shares": [{"end": "2025-01-15", "val": 16e9, "filed": "2025-01-30", "form": "10-K", "accn": "x"}]}}}}}


def fixture_sec_fetchers(ticker_list) -> dict:
    tickers = {str(i): {"cik_str": 1000 + i, "ticker": t, "title": f"SYNTHETIC {t}"} for i, t in enumerate(ticker_list)}
    return {"tickers": lambda cfg: tickers,
            "facts": lambda cik, cfg: synthetic_companyfacts(base_rev=60e9 + (cik % 7) * 15e9),
            "submissions": lambda cik, cfg: {"filings": {"recent": {
                "form": ["8-K", "10-Q", "8-K", "4"], "filingDate": ["2025-02-01", "2025-01-30", "2024-12-10", "2024-12-01"],
                "accessionNumber": ["0000000000-25-000001", "0000000000-25-000002", "0000000000-24-000003", "0000000000-24-000004"],
                "primaryDocument": ["a.htm", "b.htm", "c.htm", "d.htm"], "items": ["2.02,9.01", "", "5.02", ""],
                "reportDate": ["2025-02-01", "2024-12-31", "2024-12-10", "2024-12-01"],
                "acceptanceDateTime": ["2025-01-30T21:30:00.000Z", "2025-01-31T11:00:00.000Z", "2024-12-10T13:00:00.000Z", "2024-12-01T15:00:00.000Z"]}}}}


def fixture_news(ticker: str, cfg: ResearchConfig) -> pd.DataFrame:
    now = pd.Timestamp.now(tz="UTC")
    heads = [f"{ticker} (SYNTHETIC) reports quarterly earnings", f"{ticker} (SYNTHETIC) raises full-year outlook",
             f"{ticker} (SYNTHETIC) CEO steps down"]
    from .events import categorize_headline
    return pd.DataFrame([{"Date": now - pd.Timedelta(days=i * 3), "Ticker": ticker, "Source": LABEL, "Category": categorize_headline(h),
                          "Headline": h, "Summary": "", "Status": "Unverified (third-party headline)", "Link": "", "Financial context": ""}
                         for i, h in enumerate(heads)])


class FakeTicker:
    """Stands in for yfinance.Ticker in fixture mode (SYNTHETIC)."""
    def __init__(self, symbol): self.symbol = symbol
    info = {"forwardEps": 7.5}
    institutional_holders = pd.DataFrame({"Holder": ["SYNTHETIC FUND A", "SYNTHETIC FUND B"], "Shares": [1.0e9, 8.0e8], "pctHeld": [0.065, 0.052]})
    recommendations = pd.DataFrame({"period": ["0m", "-1m"], "strongBuy": [5, 5], "buy": [10, 9], "hold": [8, 9], "sell": [1, 1], "strongSell": [0, 0]})
    def get_earnings_dates(self, limit=8):
        d = pd.date_range(pd.Timestamp.now().normalize() - pd.Timedelta(days=200), periods=limit, freq="91D")
        return pd.DataFrame({"EPS Estimate": 1.5, "Reported EPS": [1.6] * (limit - 2) + [np.nan] * 2}, index=d)
