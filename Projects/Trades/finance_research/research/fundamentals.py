"""Company fundamentals from SEC EDGAR (official filings: XBRL 'companyfacts' + 'submissions').

SEC requires a descriptive User-Agent with contact details (set SEC_USER_AGENT="Your Name you@example.com").
Quarterly values that are not reported directly (e.g. fiscal Q4, cash-flow items that filings report year-to-date)
are DERIVED by differencing year-to-date facts and are labelled as derived. EPS derived this way is approximate.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .http import DataSourceError, http_get
from .storage import DataStore, utc_now

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

FLOW = {  # metric -> candidate us-gaap tags (priority order), unit
    "Revenue": (["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                 "RevenueFromContractWithCustomerIncludingAssessedTax"], "USD"),
    "Gross profit": (["GrossProfit"], "USD"),
    "Operating income": (["OperatingIncomeLoss"], "USD"),
    "Net income": (["NetIncomeLoss", "ProfitLoss"], "USD"),
    "EPS (diluted)": (["EarningsPerShareDiluted"], "USD/shares"),
    "Operating cash flow": (["NetCashProvidedByUsedInOperatingActivities"], "USD"),
    "Capex": (["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"], "USD"),
    "D&A": (["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
             "DepreciationAmortizationAndAccretionNet"], "USD"),
}
INSTANT = {
    "Cash & equivalents": (["CashAndCashEquivalentsAtCarryingValue",
                            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"], "USD"),
    "Long-term debt": (["LongTermDebtNoncurrent", "LongTermDebt"], "USD"),
    "Short-term debt": (["LongTermDebtCurrent", "DebtCurrent", "ShortTermBorrowings", "CommercialPaper"], "USD"),
    "Total equity": (["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"], "USD"),
    "Total assets": (["Assets"], "USD"),
    "Total liabilities": (["Liabilities"], "USD"),
}
EDGAR_8K_ITEMS = {
    "2.02": "Earnings", "7.01": "Corporate announcement (Reg FD)", "8.01": "Corporate announcement (other events)",
    "5.02": "Management changes", "1.01": "Mergers & acquisitions / material agreements", "2.01": "Mergers & acquisitions / material agreements",
    "1.02": "Mergers & acquisitions / material agreements", "2.03": "Corporate financing", "5.07": "Shareholder vote",
    "5.03": "Governance", "3.02": "Corporate financing", "1.05": "Cybersecurity incident", "9.01": "Exhibits",
}


# ------------------------------------------------------------------------------- SEC fetchers
def _headers(cfg: ResearchConfig) -> dict:
    if not cfg.sec_user_agent:
        raise DataSourceError("SEC_USER_AGENT not set (SEC requires 'Name email@example.com'); SEC datasets skipped")
    return {"User-Agent": cfg.sec_user_agent, "Accept-Encoding": "gzip, deflate"}


def sec_fetch_tickers(cfg: ResearchConfig) -> dict:
    return http_get(SEC_TICKERS_URL, headers=_headers(cfg), timeout=cfg.http_timeout, retries=cfg.http_retries).json()


def sec_fetch_facts(cik: int, cfg: ResearchConfig) -> dict:
    return http_get(SEC_FACTS_URL.format(cik=cik), headers=_headers(cfg), timeout=cfg.http_timeout, retries=cfg.http_retries).json()


def sec_fetch_submissions(cik: int, cfg: ResearchConfig) -> dict:
    return http_get(SEC_SUBMISSIONS_URL.format(cik=cik), headers=_headers(cfg), timeout=cfg.http_timeout, retries=cfg.http_retries).json()


def _cached_or_fetch(store: DataStore, cfg: ResearchConfig, name: str, ttl_key: str, fetch: Callable[[], dict]):
    c = store.cached_json("fundamentals", name, max_age_hours=cfg.cache_hours[ttl_key])
    if c is not None:
        return c[0], True, c[1]["retrieved_utc"]
    obj = fetch()
    store.save_raw_json("fundamentals", name, "sec_edgar", obj)
    return obj, False, utc_now().isoformat(timespec="seconds")


def ticker_to_cik(ticker: str, tickers_json: dict) -> Optional[tuple]:
    t = ticker.upper().replace("-", ".")
    for rec in tickers_json.values():
        if rec.get("ticker", "").upper() in (t, ticker.upper()):
            return int(rec["cik_str"]), rec.get("title", "")
    return None


# ------------------------------------------------------------------------------- parsing
def _facts_frame(js: dict, tags: List[str], unit: str) -> pd.DataFrame:
    """All facts for the best tag among `tags` (the one with the most recent period end)."""
    best, best_end = None, None
    gaap = js.get("facts", {}).get("us-gaap", {})
    for i, tag in enumerate(tags):
        node = gaap.get(tag)
        if not node or unit not in node.get("units", {}):
            continue
        df = pd.DataFrame(node["units"][unit])
        if df.empty:
            continue
        end = pd.to_datetime(df["end"]).max()
        if best is None or end > best_end:
            best, best_end = (tag, df), end
    if best is None:
        return pd.DataFrame(columns=["tag", "start", "end", "val", "form", "filed", "accn"])
    tag, df = best
    df = df.copy()
    df["tag"] = tag
    df["end"] = pd.to_datetime(df["end"])
    df["start"] = pd.to_datetime(df["start"]) if "start" in df else pd.NaT
    df["filed"] = pd.to_datetime(df["filed"])
    # keep the most recently filed value for each (start, end): later filings carry restatements
    df = df.sort_values("filed").drop_duplicates(["start", "end"], keep="last")
    return df[["tag", "start", "end", "val", "form", "filed", "accn"]].reset_index(drop=True)


def derive_quarters(f: pd.DataFrame) -> pd.DataFrame:
    """Discrete fiscal quarters from reported 3-month facts, else by differencing same-start YTD facts."""
    cols = ["period_start", "period_end", "value", "derivation", "form", "filed", "accn"]
    if f.empty or f["start"].isna().all():
        return pd.DataFrame(columns=cols)
    f = f.dropna(subset=["start"]).copy()
    f["days"] = (f["end"] - f["start"]).dt.days
    out, seen_ends = [], set()
    for _, r in f[(f.days >= 80) & (f.days <= 100)].iterrows():
        out.append((r.start, r.end, r.val, "reported (3-month)", r.form, r.filed, r.accn))
        seen_ends.add(r.end)
    for s, g in f[(f.days >= 80) & (f.days <= 380)].groupby("start"):
        g = g.sort_values("end")
        for _, cur in g[g.days >= 170].iterrows():
            if cur.end in seen_ends:
                continue
            prev = g[(g.end < cur.end) & ((cur.days - g.days) >= 80) & ((cur.days - g.days) <= 100)]
            if prev.empty:
                continue
            p = prev.iloc[-1]
            label = {1: "derived: 6M - 3M YTD", 2: "derived: 9M - 6M YTD"}.get(round(p.days / 91), "derived: FY - 9M YTD")
            out.append((p.end + pd.Timedelta(days=1), cur.end, cur.val - p.val, label, cur.form,
                        max(cur.filed, p.filed), cur.accn))
            seen_ends.add(cur.end)
    # fallback: FY value minus the three discrete quarters of the same fiscal year (when no 9M YTD fact exists)
    disc = pd.DataFrame(out, columns=cols)
    for _, fy in f[(f.days >= 350) & (f.days <= 380)].iterrows():
        if fy.end in seen_ends:
            continue
        qs3 = disc[(disc.period_start >= fy.start - pd.Timedelta(days=5)) & (disc.period_end < fy.end)
                   & (disc.period_end > fy.start)].sort_values("period_end")
        if len(qs3) == 3 and (qs3.period_end.diff().dropna().dt.days.between(80, 100)).all() \
                and (fy.end - qs3.period_end.iloc[-1]).days in range(80, 101):
            out.append((qs3.period_end.iloc[-1] + pd.Timedelta(days=1), fy.end, fy.val - qs3.value.sum(),
                        "derived: FY - (Q1+Q2+Q3)", fy.form, max([fy.filed] + list(qs3.filed)), fy.accn))
            seen_ends.add(fy.end)
    q = pd.DataFrame(out, columns=cols).sort_values("period_end").reset_index(drop=True)
    return q


def derive_annual(f: pd.DataFrame) -> pd.DataFrame:
    cols = ["period_start", "period_end", "value", "form", "filed", "accn"]
    if f.empty or f["start"].isna().all():
        return pd.DataFrame(columns=cols)
    f = f.dropna(subset=["start"]).copy()
    f["days"] = (f["end"] - f["start"]).dt.days
    a = f[(f.days >= 350) & (f.days <= 380)].rename(columns={"start": "period_start", "end": "period_end", "val": "value"})
    return a[cols].sort_values("period_end").reset_index(drop=True)


def parse_companyfacts(js: dict) -> dict:
    """Return {'quarterly': wide df, 'annual': wide df, 'meta_q': df, 'meta_a': df, 'shares': (value, date) or None, 'missing': [...]}."""
    q_cols, a_cols, missing = {}, {}, []
    meta_q: Dict[pd.Timestamp, dict] = {}
    meta_a: Dict[pd.Timestamp, dict] = {}
    deriv: Dict[tuple, str] = {}
    tag_used = {}
    for metric, (tags, unit) in FLOW.items():
        f = _facts_frame(js, tags, unit)
        if f.empty:
            missing.append(metric)
            continue
        tag_used[metric] = f["tag"].iloc[0]
        q, a = derive_quarters(f), derive_annual(f)
        q_cols[metric] = q.set_index("period_end")["value"]
        a_cols[metric] = a.set_index("period_end")["value"]
        for _, r in q.iterrows():
            m = meta_q.setdefault(r.period_end, {"filed": r.filed, "form": r.form, "accn": r.accn, "derived": []})
            m["filed"] = max(m["filed"], r.filed)
            if r.derivation.startswith("derived"):
                m["derived"].append(metric)
        for _, r in a.iterrows():
            m = meta_a.setdefault(r.period_end, {"filed": r.filed, "form": r.form, "accn": r.accn})
            m["filed"] = max(m["filed"], r.filed)
    quarterly = pd.DataFrame(q_cols).sort_index()
    annual = pd.DataFrame(a_cols).sort_index()
    for metric, (tags, unit) in INSTANT.items():
        f = _facts_frame(js, tags, unit)
        if f.empty:
            missing.append(metric)
            continue
        tag_used[metric] = f["tag"].iloc[0]
        s = f.set_index("end")["val"]
        s = s[~s.index.duplicated(keep="last")]
        quarterly[metric] = s.reindex(quarterly.index)
        annual[metric] = s.reindex(annual.index)
    shares = None
    dei = js.get("facts", {}).get("dei", {}).get("EntityCommonStockSharesOutstanding")
    if dei and "shares" in dei.get("units", {}):
        d = pd.DataFrame(dei["units"]["shares"])
        d["end"], d["filed"] = pd.to_datetime(d["end"]), pd.to_datetime(d["filed"])
        d = d.sort_values(["end", "filed"])
        # multiple share classes can be reported on one cover page: sum values sharing the latest (end, filed)
        last = d[(d.end == d.end.iloc[-1]) & (d.filed == d[d.end == d.end.iloc[-1]].filed.max())]
        shares = (float(last["val"].sum()), d.end.iloc[-1], len(last))
    return {"quarterly": quarterly, "annual": annual, "meta_q": pd.DataFrame(meta_q).T.sort_index(),
            "meta_a": pd.DataFrame(meta_a).T.sort_index(), "shares": shares, "missing": missing, "tags": tag_used}


# ------------------------------------------------------------------------------- derived metrics
def add_derived(df: pd.DataFrame, annual: bool = False) -> pd.DataFrame:
    d = df.copy()
    g = lambda c: d[c] if c in d else pd.Series(np.nan, index=d.index)
    d["Gross margin %"] = g("Gross profit") / g("Revenue") * 100
    d["Operating margin %"] = g("Operating income") / g("Revenue") * 100
    d["Net margin %"] = g("Net income") / g("Revenue") * 100
    d["Free cash flow"] = g("Operating cash flow") - g("Capex")        # capex missing -> NaN (not 0)
    d["Total debt"] = g("Long-term debt") + g("Short-term debt")        # either component missing -> NaN
    d["Debt-to-equity"] = d["Total debt"] / g("Total equity")
    d["EBITDA"] = g("Operating income") + g("D&A")
    return d


def ttm(quarterly: pd.DataFrame, metric: str) -> pd.Series:
    """Trailing-4-quarter sum, only when the 4 quarters are contiguous (~91 days apart)."""
    if metric not in quarterly:
        return pd.Series(dtype=float)
    s = quarterly[metric]
    gaps = pd.Series(quarterly.index, index=quarterly.index).diff().dt.days
    contiguous = gaps.rolling(3).apply(lambda x: float(((x > 70) & (x < 115)).all()), raw=True) == 1
    out = s.rolling(4, min_periods=4).sum().where(contiguous)
    return out


def comparison_table(parsed: dict) -> pd.DataFrame:
    """Latest quarter vs previous quarter vs same quarter prior year, plus latest two annual periods."""
    q = add_derived(parsed["quarterly"])
    a = add_derived(parsed["annual"], True)
    if q.empty:
        return pd.DataFrame()
    q = q.dropna(how="all", subset=[c for c in ("Revenue", "Net income", "Operating income") if c in q] or None)
    last = q.index[-1]
    prev = q.index[-2] if len(q) > 1 else None
    py_candidates = q.index[(abs((q.index - (last - pd.DateOffset(years=1))).days) <= 20)]
    py = py_candidates[0] if len(py_candidates) else None
    ratio_like = {"Gross margin %", "Operating margin %", "Net margin %", "Debt-to-equity"}
    metrics = ["Revenue", "Gross profit", "Gross margin %", "Operating income", "Operating margin %", "Net income",
               "Net margin %", "EPS (diluted)", "Operating cash flow", "Capex", "Free cash flow", "Cash & equivalents",
               "Total debt", "Debt-to-equity", "Total equity"]
    rows = []
    for m in metrics:
        if m not in q:
            rows.append({"Metric": m, "Latest Q": np.nan, "Previous Q": np.nan, "Prior-year Q": np.nan,
                         "QoQ %": np.nan, "YoY %": np.nan, "Latest FY": np.nan, "Previous FY": np.nan, "FY growth %": np.nan,
                         "Note": "UNAVAILABLE from source"})
            continue
        v = lambda idx: q.loc[idx, m] if idx is not None and idx in q.index else np.nan
        chg = lambda a_, b_: (a_ / b_ - 1) * 100 if pd.notna(a_) and pd.notna(b_) and b_ not in (0,) and m not in ratio_like else np.nan
        fy = lambda i: a.iloc[i][m] if len(a) >= abs(i) and m in a else np.nan
        note = "derived (see derivation flags)" if m in (parsed["meta_q"].loc[last, "derived"] if last in parsed["meta_q"].index else []) else ""
        rows.append({"Metric": m, "Latest Q": v(last), "Previous Q": v(prev), "Prior-year Q": v(py),
                     "QoQ %": chg(v(last), v(prev)), "YoY %": chg(v(last), v(py)),
                     "Latest FY": fy(-1), "Previous FY": fy(-2), "FY growth %": chg(fy(-1), fy(-2)), "Note": note})
    t = pd.DataFrame(rows).set_index("Metric")
    t.attrs.update(latest_q=last, previous_q=prev, prior_year_q=py, latest_fy=a.index[-1] if len(a) else None)
    return t


def fundamentals_metadata(parsed: dict, cik: int) -> pd.DataFrame:
    """Reporting period, publication (filing) date, form and source link for each of the latest periods."""
    rows = []
    for kind, key in (("Quarter", "meta_q"), ("Annual", "meta_a")):
        m = parsed[key]
        for end in list(m.index[-5:]):
            r = m.loc[end]
            accn = str(r["accn"]).replace("-", "")
            rows.append({"Period type": kind, "Period end": end.date(), "Filed (publication) date": pd.Timestamp(r["filed"]).date(),
                         "Form": r["form"], "Source": f"SEC EDGAR https://www.sec.gov/Archives/edgar/data/{cik}/{accn}/",
                         "Derived metrics": ", ".join(r["derived"]) if isinstance(r.get("derived"), list) and r["derived"] else "-"})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------------------- orchestration
def get_fundamentals(ticker: str, cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor,
                     fetchers: Optional[dict] = None, source_label: str = "SEC EDGAR") -> dict:
    fetchers = fetchers or {"tickers": sec_fetch_tickers, "facts": sec_fetch_facts, "submissions": sec_fetch_submissions}
    ds, ds_f = f"Fundamentals: {ticker}", f"Filings list: {ticker}"
    res = {"ok": False, "ticker": ticker, "errors": []}
    try:
        tj, _, _ = _cached_or_fetch(store, cfg, "sec_company_tickers", "fundamentals", lambda: fetchers["tickers"](cfg))
        hit = ticker_to_cik(ticker, tj)
        if hit is None:
            raise DataSourceError(f"ticker {ticker} not found in SEC company list (non-US filer?)")
        cik, title = hit
        facts, from_cache, retrieved = _cached_or_fetch(store, cfg, f"{ticker}_companyfacts", "fundamentals",
                                                        lambda: fetchers["facts"](cik, cfg))
        parsed = parse_companyfacts(facts)
        q = parsed["quarterly"]
        if q.empty:
            raise DataSourceError("no usable XBRL facts parsed (taxonomy/tags not recognised)")
        meta_q = parsed["meta_q"]
        latest_q = q.index.max()
        miss = parsed["missing"]
        monitor.add(dataset=ds, source=f"{source_label} XBRL companyfacts" + (" (cache)" if from_cache else ""), retrieved_utc=retrieved,
                    latest_observation=str(latest_q.date()), reporting_period=f"fiscal quarter ending {latest_q.date()}",
                    publication_date=str(pd.Timestamp(meta_q.loc[latest_q, "filed"]).date()), frequency="Quarterly/Annual",
                    delay_class="Latest reported quarter", quality_status="WARN" if miss else "OK", from_cache=from_cache,
                    error_status="none", note=("missing metrics: " + ", ".join(miss)) if miss else "")
        res.update(ok=True, cik=cik, name=title, parsed=parsed, table=comparison_table(parsed),
                   metadata=fundamentals_metadata(parsed, cik), ttm={m: ttm(add_derived(q), m) for m in
                   ("Revenue", "Net income", "EPS (diluted)", "Free cash flow", "EBITDA", "Operating income")})
    except Exception as e:
        monitor.add_failure(ds, source_label, f"{type(e).__name__}: {str(e)[:200]}", "Quarterly/Annual")
        res["errors"].append(str(e))
        return res
    try:
        sub, fc2, retr2 = _cached_or_fetch(store, cfg, f"{ticker}_submissions", "filings", lambda: fetchers["submissions"](cik, cfg))
        events = filings_to_events(sub, ticker, cik)
        res["filings"] = events
        last_pub = events["Date"].max() if len(events) else None
        monitor.add(dataset=ds_f, source=f"{source_label} submissions" + (" (cache)" if fc2 else ""), retrieved_utc=retr2,
                    latest_observation=str(last_pub.date()) if last_pub is not None else None,
                    publication_date=str(last_pub.date()) if last_pub is not None else None, frequency="Event",
                    delay_class="Latest filing publication", quality_status="OK", from_cache=fc2)
    except Exception as e:
        monitor.add_failure(ds_f, source_label, f"{type(e).__name__}: {str(e)[:200]}", "Event")
        res["errors"].append(str(e))
    return res


def filings_to_events(sub: dict, ticker: str, cik: int, limit: int = 40,
                      forms=("8-K", "10-K", "10-Q", "6-K", "20-F", "40-F", "DEF 14A")) -> pd.DataFrame:
    rec = sub.get("filings", {}).get("recent", {})
    if not rec or "form" not in rec:
        return pd.DataFrame(columns=["Date", "Ticker", "Source", "Category", "Headline", "Status", "Link"])
    df = pd.DataFrame({k: rec[k] for k in ("form", "filingDate", "accessionNumber", "primaryDocument", "items", "reportDate", "acceptanceDateTime") if k in rec})
    df = df[df.form.isin(forms)].head(limit)
    rows = []
    for _, r in df.iterrows():
        items = [i.strip() for i in str(r.get("items", "") or "").split(",") if i.strip()]
        if r.form == "8-K":
            cats = sorted({EDGAR_8K_ITEMS.get(i, "Corporate announcement (other)") for i in items if i != "9.01"}) or ["Corporate announcement (other)"]
            headline = "8-K current report" + (f" - Items {', '.join(items)}" if items else "")
        elif r.form in ("10-K", "10-Q", "20-F", "40-F"):
            cats, headline = ["Earnings"], f"{r.form} periodic report (period {r.get('reportDate', '')})"
        else:
            cats, headline = ["Governance"], f"{r.form} filing"
        acc = str(r.accessionNumber).replace("-", "")
        accepted = pd.to_datetime(r.get("acceptanceDateTime"), utc=True, errors="coerce")   # exact SEC acceptance time (UTC)
        when = accepted if pd.notna(accepted) else pd.Timestamp(r.filingDate)                # fall back to date only
        rows.append({"Date": when, "Ticker": ticker, "Source": "SEC EDGAR (primary source)",
                     "Category": " / ".join(cats), "Headline": headline,
                     "Status": "Verified (official filing)",
                     "Link": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{r.primaryDocument}"})
    return pd.DataFrame(rows)
