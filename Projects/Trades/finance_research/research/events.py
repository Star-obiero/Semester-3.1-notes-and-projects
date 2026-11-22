"""News & events: SEC filings (primary, verified), third-party headlines (unverified), manual CSV import."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

import re

import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .storage import DataStore, utc_now

EVENT_COLUMNS = ["Date", "Ticker", "Source", "Category", "Headline", "Summary", "Status", "Link", "Financial context"]
CATEGORIES = ["Earnings", "Company guidance", "Product announcements", "Regulation", "Management changes",
              "Mergers & acquisitions", "Industry developments", "Macroeconomic events", "Geopolitical developments", "Other"]
KEYWORDS = {
    "Earnings": ["earnings", "eps", "quarterly results", "revenue", "profit", "q1", "q2", "q3", "q4"],
    "Company guidance": ["guidance", "outlook", "forecast*", "raises", "cuts", "expects"],
    "Product announcements": ["launch*", "unveil*", "announces new", "product*", "release*", "introduces"],
    "Regulation": ["regulat*", "antitrust", "sec", "fda", "faa", "lawsuit", "fine", "probe", "investigation", "tariff*"],
    "Management changes": ["ceo", "cfo", "resign*", "appoint*", "steps down", "step down", "executive", "chairman"],
    "Mergers & acquisitions": ["acquire*", "acquisition*", "merger*", "buyout", "takeover", "stake", "divest*"],
    "Macroeconomic events": ["fed", "inflation", "cpi", "interest rate*", "jobs report", "gdp", "recession"],
    "Geopolitical developments": ["war", "sanction*", "china", "russia", "ukraine", "middle east", "election*"],
    "Industry developments": ["industry", "sector", "supply chain", "demand", "market share", "competitor*"],
}


def _pattern(kw: str) -> "re.Pattern":
    """Whole-word match; a trailing '*' means prefix match (e.g. 'regulat*' -> regulation, regulatory)."""
    kw = kw.strip().lower()
    return re.compile(r"\b" + re.escape(kw.rstrip("*")) + ("" if kw.endswith("*") else r"\b"))


def categorize_headline(text: str) -> str:
    """Keyword heuristic only (can be wrong); category is a triage aid, not a classification of fact."""
    t = text.lower()
    for cat, kws in KEYWORDS.items():
        if any(_pattern(k).search(t) for k in kws):
            return cat
    return "Other"


def fetch_yahoo_news(ticker: str, cfg: ResearchConfig) -> pd.DataFrame:
    """Headlines via yfinance (third-party aggregator, schema changes between versions -> parsed defensively)."""
    import yfinance as yf
    items = yf.Ticker(ticker).news or []
    rows = []
    for it in items[: cfg.news_items]:
        c = it.get("content", it)
        title = c.get("title") or it.get("title")
        if not title:
            continue
        ts = c.get("pubDate") or it.get("providerPublishTime")
        date = pd.to_datetime(ts, unit="s", utc=True) if isinstance(ts, (int, float)) else pd.to_datetime(ts, utc=True, errors="coerce")
        prov = (c.get("provider") or {}).get("displayName") or it.get("publisher") or "unknown"
        link = ((c.get("canonicalUrl") or {}).get("url")) or it.get("link") or ""
        rows.append({"Date": date, "Ticker": ticker, "Source": f"Yahoo Finance / {prov}", "Category": categorize_headline(title),
                     "Headline": title, "Summary": c.get("summary", "") or "", "Status": "Unverified (third-party headline)",
                     "Link": link, "Financial context": ""})
    if not rows:
        raise RuntimeError("no news items returned")
    return pd.DataFrame(rows)


def get_news(ticker: str, cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor, fetcher=fetch_yahoo_news,
             source_label: str = "Yahoo Finance (yfinance)") -> pd.DataFrame:
    ds = f"News: {ticker}"
    c = store.cached_frame("news", ticker, max_age_hours=cfg.cache_hours["news"])
    try:
        if c is not None:
            df, m = c
            df["Date"] = pd.to_datetime(df["Date"], utc=True, errors="coerce")
            fc, retrieved, src = True, m["retrieved_utc"], f"{source_label} (cache)"
        else:
            df = fetcher(ticker, cfg)
            store.save_raw_frame("news", ticker, "yahoo", df.set_index("Date"))
            fc, retrieved, src = False, utc_now().isoformat(timespec="seconds"), source_label
            df = df.reset_index(drop=True)
        if "Date" not in df.columns:
            df = df.reset_index()
        latest = pd.to_datetime(df["Date"], utc=True, errors="coerce").max()
        monitor.add(dataset=ds, source=src, retrieved_utc=str(retrieved), latest_observation=str(latest) if pd.notna(latest) else None,
                    frequency="Event", delay_class="Delayed", quality_status="WARN",
                    note="third-party headlines: unverified until confirmed against primary sources", from_cache=fc)
        return df
    except Exception as e:
        monitor.add_failure(ds, source_label, f"{type(e).__name__}: {str(e)[:200]}", "Event")
        return pd.DataFrame(columns=EVENT_COLUMNS)


def load_manual_events(path: str, monitor: Optional[FreshnessMonitor] = None) -> pd.DataFrame:
    """Import researcher-entered events (see config/news_import_template.csv). Status defaults to Unverified."""
    p = Path(path)
    if not p.is_file():
        return pd.DataFrame(columns=EVENT_COLUMNS)
    df = pd.read_csv(p)
    for c in EVENT_COLUMNS:
        if c not in df:
            df[c] = ""
    df["Date"] = pd.to_datetime(df["Date"], utc=True, errors="coerce")
    df["Status"] = df["Status"].replace("", pd.NA).fillna("Unverified (manual entry)")
    df["Source"] = df["Source"].replace("", pd.NA).fillna("manual")
    if monitor is not None and len(df):
        monitor.add(dataset="News: manual CSV", source=str(p), retrieved_utc=utc_now().isoformat(timespec="seconds"),
                    latest_observation=str(df["Date"].max()), frequency="Event", delay_class="Delayed", quality_status="WARN",
                    note="manually entered; verify against primary sources")
    return df[EVENT_COLUMNS]


def consolidate_events(*frames: pd.DataFrame) -> pd.DataFrame:
    parts = []
    for f in frames:
        if f is None or f.empty:
            continue
        g = f.copy()
        for c in EVENT_COLUMNS:
            if c not in g:
                g[c] = ""
        g["Date"] = pd.to_datetime(g["Date"], utc=True, errors="coerce")
        parts.append(g[EVENT_COLUMNS])
    if not parts:
        return pd.DataFrame(columns=EVENT_COLUMNS)
    return pd.concat(parts).sort_values("Date", ascending=False).reset_index(drop=True)


def attach_price_context(events: pd.DataFrame, closes: pd.DataFrame) -> pd.DataFrame:
    """Add the return of the session in which the market could FIRST react (descriptive context, not causation).

    * Timestamp after the 16:00 New York close  -> next session's return (after-close earnings releases).
    * Timestamp before 09:30 or on a non-trading day -> first session on/after the event day.
    * Timestamp during market hours -> that session (it also contains the pre-event move; labelled 'intraday').
    * Date-only events (no release time known) -> BOTH the same-day and the next-session return are shown.
    """
    ev = events.copy()
    rets = closes.pct_change(fill_method=None) * 100
    out = []
    for _, r in ev.iterrows():
        t, d = r["Ticker"], r["Date"]
        if pd.isna(d) or t not in rets:
            out.append("")
            continue
        d = d if d.tzinfo else d.tz_localize("UTC")
        s = rets[t].dropna()
        on_or_after = lambda day: s[s.index >= day]
        after = lambda day: s[s.index > day]
        fmt = lambda x: f"{x.iloc[0]:+.2f}% ({x.index[0].date()})" if len(x) else "n/a"
        if (d.hour, d.minute, d.second) == (0, 0, 0):                      # date only: release time unknown
            day = d.tz_convert(None).normalize()
            same = on_or_after(day)
            nxt = after(same.index[0]) if len(same) else same
            out.append(f"release time unknown - same session {fmt(same)} | next session {fmt(nxt)}")
            continue
        et = d.tz_convert("America/New_York")
        day = et.tz_localize(None).normalize()
        mins = et.hour * 60 + et.minute
        if mins >= 16 * 60:
            out.append(f"released {et:%H:%M} ET (after close) - next session {fmt(after(day))}")
        elif mins < 9 * 60 + 30:
            out.append(f"released {et:%H:%M} ET (pre-market) - first session {fmt(on_or_after(day))}")
        else:
            out.append(f"released {et:%H:%M} ET (intraday) - same session {fmt(on_or_after(day))}, includes pre-event move")
    ev["Financial context"] = out
    return ev
