"""Freshness & reliability monitor for the market-structure datasets.

Labels: Fresh | Delayed | Stale | Missing | Unable to verify.

* Price-derived datasets are judged by *business days between the last bar and today (New York date)*; holidays are not
  modelled, so a long weekend can show 'Delayed' for a perfectly current series (conservative by design).
* Event feeds are judged by the age of the retrieval, because their "observation date" is a future date.
* Nothing here ever calls a dataset live: every price label is end-of-day/delayed at best.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor

LABELS = ("Fresh", "Delayed", "Stale", "Missing", "Unable to verify")
STATUS_TO_QUALITY = {"Fresh": "OK", "Delayed": "WARN", "Stale": "WARN", "Unable to verify": "WARN", "Missing": "FAIL"}
COLUMNS = ["Dataset", "Data source", "Retrieved (UTC)", "Last observation date", "Expected update frequency", "Data delay (business days)",
           "Freshness status", "Missing values", "Validation status", "Source reliability limitations", "Notes"]

LIMITS = {
    "price": "Unofficial/free vendor; end-of-day (never real-time); the newest bar can be partial; no SLA; splits/dividends can be restated.",
    "derived": "Computed from the price history above, so it inherits every price limitation; describes the past only.",
    "calendar_third_party": "Third-party calendar; dates can be projected or revised; coverage varies by company.",
    "calendar_official": "Schedule republished from the agency/central bank; dates can change; parser/API layout can change.",
    "filings": "Official filing metadata; only reflects what has been filed, not what is expected.",
    "headlines": "Third-party headlines; unverified; coverage and schema vary.",
    "manual": "Researcher-entered; accuracy depends on the source URL you provide; not validated against the source.",
}


def _et_today(now: pd.Timestamp) -> pd.Timestamp:
    now = now if now.tzinfo else now.tz_localize("UTC")
    return pd.Timestamp(now.tz_convert("America/New_York").date())


def business_lag(last: Optional[pd.Timestamp], now: pd.Timestamp) -> int:
    """Business days from the last observation to today (New York date). -1 if unknown. Holidays are not modelled."""
    if last is None or pd.isna(last):
        return -1
    return int(np.busday_count(pd.Timestamp(last).date(), _et_today(now).date()))


def classify_price_freshness(lag: int, fresh_max: int = 1, delayed_max: int = 4) -> str:
    if lag < 0:
        return "Missing"
    if lag <= fresh_max:
        return "Fresh"
    return "Delayed" if lag <= delayed_max else "Stale"


def classify_retrieval_age(retrieved_utc: Optional[str], now: pd.Timestamp, fresh_hours: float = 24, delayed_hours: float = 24 * 7) -> str:
    if not retrieved_utc:
        return "Unable to verify"
    t = pd.to_datetime(retrieved_utc, utc=True, errors="coerce")
    if pd.isna(t):
        return "Unable to verify"
    age = (now - t).total_seconds() / 3600
    if age < -1:                                # retrieval stamped in the future -> cannot trust it
        return "Unable to verify"
    return "Fresh" if age <= fresh_hours else "Delayed" if age <= delayed_hours else "Stale"


def price_checks(df: pd.DataFrame, now: pd.Timestamp, *, extreme_move: float = 0.15, window: int = 60) -> dict:
    """Facts about the price frame that bear on reliability (flags only; nothing is altered or removed)."""
    out = {"n": len(df), "issues": []}
    if df is None or df.empty or "Close" not in df:
        out["issues"].append("no price data")
        return out
    d = df.sort_index()
    close = d["Close"]
    out["last_date"] = close.dropna().index[-1] if close.notna().any() else None
    tail = d.tail(window)
    out["missing_close_tail"] = int(tail["Close"].isna().sum())
    out["missing_hl_tail"] = int(tail[["High", "Low"]].isna().any(axis=1).sum()) if {"High", "Low"} <= set(d.columns) else window
    r = close.pct_change(fill_method=None).tail(window)
    ext = r[r.abs() > extreme_move]
    out["extreme_moves"] = [(i.date(), float(v) * 100) for i, v in ext.items()]
    if len(out["extreme_moves"]):
        out["issues"].append(f"{len(ext)} single-session move(s) above {extreme_move:.0%} in the last {window} bars "
                             f"(largest {max(ext.abs()) * 100:.1f}%) - verify against a second source, could be real or a vendor/split artifact")
    if "Volume" in d and d["Volume"].notna().sum() > 25:
        v = d["Volume"]
        med = v.iloc[-21:-1].median()
        if med and v.iloc[-1] < 0.5 * med and out.get("last_date") is not None and (pd.Timestamp(now.tz_convert("America/New_York").date()) - out["last_date"]).days <= 1:
            out["issues"].append(f"latest bar's volume is {v.iloc[-1] / med:.0%} of the prior 20-bar median - it may be a partial/incomplete session")
            out["partial_bar_suspected"] = True
    bad = ((d["High"] < d["Low"]) | (d["Close"] > d["High"] * 1.0000001) | (d["Close"] < d["Low"] * 0.9999999)).tail(250).sum() if {"High", "Low"} <= set(d.columns) else 0
    if bad:
        out["issues"].append(f"{int(bad)} OHLC-inconsistent bar(s) in the last 250")
    return out


def as_of_banner(ticker: str, last_date: Optional[pd.Timestamp], retrieved_utc: Optional[str], source: str, status: str, lag: int) -> str:
    if last_date is None:
        return f"{ticker}: price data unavailable - nothing below describes current prices."
    lag_txt = "unknown lag" if lag < 0 else f"{lag} business day(s) behind today"
    ret = f", retrieved {pd.to_datetime(retrieved_utc, utc=True):%Y-%m-%d %H:%M} UTC" if retrieved_utc and pd.notna(pd.to_datetime(retrieved_utc, utc=True, errors='coerce')) else ", retrieval time unknown"
    return (f"{ticker}: end-of-day data through {pd.Timestamp(last_date).date()} ({lag_txt}; freshness: {status}; source: {source}{ret}). "
            "Historical observations - NOT live or intraday prices.")


def build_table(ticker: str, price_df: pd.DataFrame, monitor: FreshnessMonitor, cfg: ResearchConfig, *, now: Optional[pd.Timestamp] = None,
                calendar_datasets: Optional[List[str]] = None) -> dict:
    """Freshness rows for price-derived analyses and event feeds. Also returns the checks and the as-of banner."""
    now = now or pd.Timestamp.now(tz="UTC")
    now = now if now.tzinfo else now.tz_localize("UTC")
    m = cfg.ms
    rec = next((r for r in monitor.records if r.dataset == f"Prices: {ticker}"), None)
    chk = price_checks(price_df, now) if price_df is not None and len(price_df) else {"n": 0, "issues": ["no price data"]}
    last = chk.get("last_date")
    lag = business_lag(last, now)
    pstatus = classify_price_freshness(lag, m.fresh_max_lag, m.delayed_max_lag)
    if rec is not None and not rec.retrieved_utc and pstatus != "Missing":
        pstatus = "Unable to verify"
    if rec is not None and "LIVE RETRIEVAL FAILED" in (rec.note or "") and pstatus == "Fresh":
        pstatus = "Delayed"                       # served from an old snapshot after a failed refresh
    src = (rec.source if rec else "unknown")
    retrieved = rec.retrieved_utc if rec else None
    validation = "Failed" if chk["n"] == 0 else ("Passed with warnings: " + "; ".join(chk["issues"]) if chk["issues"] else "Passed")
    need = {"Price structure (swings, trend windows)": max(m.windows.values()), "Support/resistance zones": m.sr_lookback,
            "Moving averages & crossovers": max(m.ma_windows)}
    rows = []
    if price_df is not None and len(price_df):
        miss_tail = {"Price structure (swings, trend windows)": int(price_df["Close"].tail(max(m.windows.values())).isna().sum()),
                     "Support/resistance zones": int(price_df[["High", "Low"]].tail(m.sr_lookback).isna().any(axis=1).sum()),
                     "Moving averages & crossovers": int(price_df["Close"].tail(max(m.ma_windows)).isna().sum())}
    else:
        miss_tail = {k: None for k in need}

    def add(ds, source, retr, lastobs, freq, delay, status, missing, valid, limit, note=""):
        rows.append({"Dataset": ds, "Data source": source, "Retrieved (UTC)": retr, "Last observation date": lastobs,
                     "Expected update frequency": freq, "Data delay (business days)": delay if delay is not None and delay >= 0 else "unknown",
                     "Freshness status": status, "Missing values": missing, "Validation status": valid,
                     "Source reliability limitations": limit, "Notes": note})

    add(f"Price history (OHLCV): {ticker}", src, retrieved, str(pd.Timestamp(last).date()) if last is not None else None, "Daily (trading days)",
        lag, pstatus, f"{chk.get('missing_close_tail', 'n/a')} Close gap(s) in last 60 bars" if chk["n"] else "all", validation, LIMITS["price"],
        "latest bar may be partial" if chk.get("partial_bar_suspected") else "")
    for k, need_n in need.items():
        have = chk["n"]
        enough = have >= need_n + 20
        st = pstatus if (have and enough) else ("Missing" if not have else "Unable to verify")
        add(k, f"derived from Prices: {ticker}", retrieved, str(pd.Timestamp(last).date()) if last is not None else None, "Recomputed each run",
            lag, st, miss_tail[k] if miss_tail[k] is not None else "n/a",
            "Passed" if enough else f"Insufficient history: {have} bars, {need_n + 20} needed", LIMITS["derived"])
    seen = set()
    for r in monitor.records:
        is_cal = r.dataset.startswith("MS Events:") or r.dataset.startswith("Earnings calendar:") or r.dataset.startswith("News:") \
                 or (calendar_datasets and r.dataset in calendar_datasets)
        if not is_cal or r.dataset in seen:
            continue
        seen.add(r.dataset)
        failed = r.error_status not in ("none", "", None) and not r.latest_observation
        st = "Missing" if failed else classify_retrieval_age(r.retrieved_utc, now)
        if r.from_cache and r.error_status not in ("none", "", None) and st == "Fresh":
            st = "Delayed"
        lim = LIMITS["manual"] if "manual" in r.dataset.lower() else LIMITS["headlines"] if r.dataset.startswith("News:") else \
            LIMITS["calendar_third_party"] if r.dataset.startswith("Earnings calendar") else LIMITS["calendar_official"]
        valid = "Failed" if failed else ("Passed with warnings" if r.quality_status == "WARN" else "Passed")
        add(r.dataset, r.source, r.retrieved_utc, r.latest_observation, r.frequency or "Event-driven", None, st,
            "n/a (event feed)" if not failed else "no data", valid + (f": {r.error_status[:120]}" if failed or r.error_status not in ("none", "") else ""), lim, r.note or "")
    table = pd.DataFrame(rows, columns=COLUMNS)
    return {"table": table, "checks": chk, "price_status": pstatus, "lag": lag, "banner": as_of_banner(ticker, last, retrieved, src, pstatus, lag),
            "last_date": last}


def register(monitor: FreshnessMonitor, table: pd.DataFrame, prefix: str = "MS: ") -> None:
    """Add the derived-dataset rows to the existing monitor so the original freshness table/exports include them."""
    for _, r in table.iterrows():
        if not r["Dataset"].startswith(("Price structure", "Support/resistance", "Moving averages")):
            continue
        monitor.add(dataset=prefix + r["Dataset"], source=r["Data source"], retrieved_utc=r["Retrieved (UTC)"], latest_observation=r["Last observation date"],
                    frequency=r["Expected update frequency"], delay_class="End-of-day" if r["Freshness status"] in ("Fresh", "Delayed") else "Historical" if r["Freshness status"] == "Stale" else "Unavailable",
                    quality_status=STATUS_TO_QUALITY.get(r["Freshness status"], "WARN"), error_status="none" if r["Freshness status"] != "Missing" else "no data",
                    note=f"freshness: {r['Freshness status']}")
