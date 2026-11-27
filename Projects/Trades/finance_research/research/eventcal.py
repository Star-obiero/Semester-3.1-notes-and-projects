"""Upcoming events & catalysts. NEVER invents a date.

Sources (each optional; each failure is recorded and the pipeline continues):
* Company earnings dates  - yfinance calendar already fetched by ``extras.get_extras`` (third-party => status *Estimated*)
* Recent filings / headlines - SEC EDGAR filings and headlines already fetched by the existing pipeline (past events)
* CPI, jobs report, GDP, PCE release dates - FRED release calendar (needs ``FRED_API_KEY``; schedule republished from the agencies)
* FOMC meeting dates      - the Federal Reserve's published calendar page (parsed defensively)
* Anything else (earnings calls, guidance, investor days, regulatory dates, Treasury auctions) - your own
  ``config/event_calendar.csv``. A row is only *Confirmed* if it carries a source URL; otherwise it is downgraded.

Date status vocabulary: ``Confirmed`` (published by the issuer/agency and source URL present), ``Estimated`` (third-party or
projected), ``Unverified`` (no usable source). The coverage table states plainly which categories could not be collected.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .http import DataSourceError, http_get
from .storage import DataStore, utc_now

ET = "America/New_York"
EVENT_COLUMNS = ["Event", "Date", "Time", "Category", "Scope", "Ticker", "Timing", "Days until", "Date status", "Source",
                 "Source URL", "Retrieved UTC", "Relevance", "Volatility note", "Notes"]
CATEGORIES = ["Earnings release", "Earnings call", "Company guidance", "Investor event", "Corporate announcement",
              "Regulatory development", "Company news (unverified)", "Inflation data (CPI/PCE)", "Central bank (FOMC)",
              "Employment report", "GDP release", "Treasury event", "Other"]
STATUSES = ("Confirmed", "Estimated", "Unverified")
MANUAL_COLUMNS = ["Date", "Time", "Ticker", "Event", "Category", "Date Status", "Source", "Source URL", "Notes"]

# FRED release ids; the fetcher validates the release NAME so a wrong id can never silently produce a wrong calendar.
FRED_RELEASES: Dict[int, dict] = {
    10: {"event": "CPI release (US consumer prices)", "category": "Inflation data (CPI/PCE)", "name_contains": "consumer price"},
    54: {"event": "Personal Income & Outlays (PCE prices)", "category": "Inflation data (CPI/PCE)", "name_contains": "personal income"},
    50: {"event": "Employment Situation (jobs report)", "category": "Employment report", "name_contains": "employment situation"},
    53: {"event": "GDP release (BEA)", "category": "GDP release", "name_contains": "gross domestic product"},
}
FRED_API = "https://api.stlouisfed.org/fred"
FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

MACRO_RELEVANCE = ("Market-wide release; it can move interest-rate expectations and broad market volatility. "
                   "This ticker's own sensitivity to it is not measured here.")
RELEVANCE = {
    "Earnings release": "Company-specific: results and guidance update the fundamentals the market prices.",
    "Earnings call": "Company-specific: management commentary can change expectations independent of the headline numbers.",
    "Company guidance": "Company-specific: guidance changes alter forward expectations.",
    "Investor event": "Company-specific: may bring strategy, product or capital-allocation information.",
    "Corporate announcement": "Company-specific: filing or announcement; materiality is not assessed automatically.",
    "Regulatory development": "Company/sector-specific: regulatory outcomes can change the operating or legal outlook.",
    "Company news (unverified)": "Third-party headline; relevance cannot be judged until verified against a primary source.",
    "Inflation data (CPI/PCE)": MACRO_RELEVANCE, "Central bank (FOMC)": MACRO_RELEVANCE, "Employment report": MACRO_RELEVANCE,
    "GDP release": MACRO_RELEVANCE, "Treasury event": MACRO_RELEVANCE + " Treasury events matter mainly through yields.",
    "Other": "Relevance not classified.",
}


# --------------------------------------------------------------------------------------------- validation
def validate_event_date(value, now: pd.Timestamp, *, max_years_ahead: float = 3.0) -> Tuple[Optional[pd.Timestamp], str]:
    """Return (date-only Timestamp, '') or (None, reason). Rejects unparseable, implausible or placeholder dates."""
    if value is None or (isinstance(value, float) and np.isnan(value)) or str(value).strip() == "":
        return None, "empty date"
    s = str(value).strip()
    if s.lower() in ("tbd", "tba", "n/a", "na", "unknown", "estimated", "none"):
        return None, f"non-date placeholder {s!r}"
    try:
        ts = pd.Timestamp(s)
    except (ValueError, TypeError):
        return None, f"unparseable date {s!r}"
    if pd.isna(ts):
        return None, f"unparseable date {s!r}"
    day = pd.Timestamp(ts.date())
    today = pd.Timestamp(now.tz_convert(ET).date()) if now.tzinfo else pd.Timestamp(now.date())
    if day.year < 2000:
        return None, f"implausible year in {s!r}"
    if day > today + pd.Timedelta(days=int(365 * max_years_ahead)):
        return None, f"date {day.date()} is more than {max_years_ahead:g} years ahead"
    return day, ""


def _norm_time(v) -> str:
    s = "" if v is None or (isinstance(v, float) and np.isnan(v)) else str(v).strip()
    if not s:
        return ""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?:\s*(?:ET|EST|EDT))?", s, flags=re.I)
    return f"{int(m.group(1)):02d}:{m.group(2)} ET" if m else s


def _timing(day: pd.Timestamp, now: pd.Timestamp, horizon: int, recent: int) -> Tuple[str, Optional[int]]:
    today = pd.Timestamp(now.tz_convert(ET).date())
    delta = (day - today).days
    if delta == 0:
        return "Today", 0
    if 0 < delta <= horizon:
        return "Upcoming", delta
    if delta > horizon:
        return "Beyond horizon", delta
    if -recent <= delta < 0:
        return "Recent", delta
    return "Older", delta


def _row(event, day, time, category, scope, ticker, status, source, url, retrieved, notes="", now=None, horizon=60, recent=45) -> dict:
    timing, dd = _timing(day, now, horizon, recent)
    rel = RELEVANCE.get(category, RELEVANCE["Other"])
    if timing in ("Upcoming", "Today", "Beyond horizon"):
        vol = ("May increase uncertainty/volatility around the release; says nothing about direction"
               + ("" if status == "Confirmed" else f". Date is {status.lower()} - confirm before relying on it"))
    else:
        vol = "Already occurred; its effect on price is not inferred here"
    return {"Event": event, "Date": day.date(), "Time": time or "not provided", "Category": category, "Scope": scope, "Ticker": ticker,
            "Timing": timing, "Days until": dd, "Date status": status, "Source": source, "Source URL": url, "Retrieved UTC": retrieved,
            "Relevance": rel, "Volatility note": vol, "Notes": notes}


# --------------------------------------------------------------------------------------------- earnings reaction evidence
def earnings_reaction_stats(earnings: Optional[pd.DataFrame], close: pd.Series, now: pd.Timestamp) -> dict:
    """How big were past earnings-day moves compared with an ordinary day? (descriptive; small samples)"""
    out = {"n": 0}
    if earnings is None or earnings.empty or close is None or close.dropna().empty:
        return out
    close = close.dropna().sort_index()
    rets = close.pct_change(fill_method=None).dropna() * 100
    idx = pd.DatetimeIndex(earnings.index)
    if idx.tz is None:
        idx = idx.tz_localize(ET)
    idx = idx.tz_convert(ET)
    reported = earnings["Reported EPS"].notna().to_numpy() if "Reported EPS" in earnings else np.zeros(len(idx), bool)
    moves = []
    for dt, rep in zip(idx, reported):
        if not rep or dt > now.tz_convert(ET) or (dt.hour, dt.minute) == (0, 0):
            continue
        day = pd.Timestamp(dt.date())
        pool = rets[rets.index > day] if (dt.hour * 60 + dt.minute) >= 16 * 60 else rets[rets.index >= day]
        if len(pool) and (pool.index[0] - day).days <= 5:
            moves.append((pool.index[0].date(), float(pool.iloc[0])))
    if not moves:
        return out
    a = np.array([abs(m[1]) for m in moves])
    out.update(n=len(moves), median_abs_pct=float(np.median(a)), max_abs_pct=float(a.max()), moves=moves,
               typical_daily_abs_pct=float(rets.tail(250).abs().median()))
    return out


# --------------------------------------------------------------------------------------------- source parsers
def earnings_events(ticker: str, earnings: Optional[pd.DataFrame], retrieved: str, now: pd.Timestamp, cfg: ResearchConfig,
                    stats: Optional[dict] = None) -> List[dict]:
    if earnings is None or earnings.empty:
        return []
    rows = []
    idx = pd.DatetimeIndex(earnings.index)
    if idx.tz is None:
        idx = idx.tz_localize(ET)
    idx = idx.tz_convert(ET)
    m = cfg.ms
    for dt, (_, r) in zip(idx, earnings.iterrows()):
        day, _ = validate_event_date(dt.date().isoformat(), now)
        if day is None:
            continue
        reported = ("Reported EPS" in r.index) and pd.notna(r["Reported EPS"])
        t = "" if (dt.hour, dt.minute) == (0, 0) else f"{dt:%H:%M} ET"
        if reported:
            ev = _row(f"{ticker} earnings (reported)", day, t, "Earnings release", "Company", ticker, "Confirmed",
                      "Yahoo Finance (yfinance) earnings history", f"https://finance.yahoo.com/quote/{ticker}/", retrieved,
                      "reported EPS present in the source", now, m.event_horizon_days, m.event_recent_days)
        else:
            ev = _row(f"{ticker} earnings release (date from third-party calendar)", day, t, "Earnings release", "Company", ticker, "Estimated",
                      "Yahoo Finance (yfinance) earnings calendar", f"https://finance.yahoo.com/quote/{ticker}/", retrieved,
                      "third-party date may be projected/provisional; confirm on the company's investor-relations page", now,
                      m.event_horizon_days, m.event_recent_days)
        if stats and stats.get("n") and ev["Timing"] in ("Upcoming", "Today"):
            ev["Relevance"] = (RELEVANCE["Earnings release"] + f" Over the last {stats['n']} earnings releases with usable timing, the median "
                               f"first-session move was {stats['median_abs_pct']:.1f}% in absolute terms (largest {stats['max_abs_pct']:.1f}%) versus "
                               f"{stats['typical_daily_abs_pct']:.1f}% on an ordinary day - small sample, history only.")
        rows.append(ev)
    return rows


def recent_company_events(ticker: str, sec_events: Optional[pd.DataFrame], news: Optional[pd.DataFrame], retrieved: str,
                          now: pd.Timestamp, cfg: ResearchConfig, max_news: int = 8) -> List[dict]:
    m, rows = cfg.ms, []
    cat_map = {"Earnings": "Earnings release", "Company guidance": "Company guidance", "Regulation": "Regulatory development",
               "Product announcements": "Corporate announcement", "Management changes": "Corporate announcement",
               "Mergers & acquisitions": "Corporate announcement"}
    if sec_events is not None and len(sec_events):
        for _, r in sec_events.iterrows():
            d = pd.to_datetime(r.get("Date"), utc=True, errors="coerce")
            if pd.isna(d):
                continue
            day, _ = validate_event_date(d.tz_convert(ET).date().isoformat(), now)
            timing, _dd = _timing(day, now, m.event_horizon_days, m.event_recent_days) if day is not None else ("Older", 0)
            if day is None or timing != "Recent" and timing != "Today":
                continue
            rows.append(_row(str(r.get("Headline", "SEC filing")), day, f"{d.tz_convert(ET):%H:%M} ET", cat_map.get(str(r.get("Category")), "Corporate announcement"),
                             "Company", ticker, "Confirmed", "SEC EDGAR", str(r.get("Link", "")), retrieved, "official filing (acceptance time shown)",
                             now, m.event_horizon_days, m.event_recent_days))
    if news is not None and len(news):
        n = 0
        for _, r in news.sort_values("Date", ascending=False).iterrows():
            d = pd.to_datetime(r.get("Date"), utc=True, errors="coerce")
            if pd.isna(d):
                continue
            day, _ = validate_event_date(d.tz_convert(ET).date().isoformat(), now)
            if day is None:
                continue
            timing, _dd = _timing(day, now, m.event_horizon_days, m.event_recent_days)
            if timing not in ("Recent", "Today"):
                continue
            rows.append(_row(str(r.get("Headline", "headline")), day, "", "Company news (unverified)", "Company", ticker, "Unverified",
                             str(r.get("Source", "third-party")), str(r.get("Link", "")), retrieved, "third-party headline; verify against a primary source",
                             now, m.event_horizon_days, m.event_recent_days))
            n += 1
            if n >= max_news:
                break
    return rows


def load_manual_calendar(path: str, now: pd.Timestamp, cfg: ResearchConfig) -> Tuple[List[dict], List[str]]:
    """Researcher-entered events. Returns (rows, rejection messages). Bad rows are rejected loudly, never repaired silently."""
    import os
    if not path or not os.path.isfile(path):
        return [], []
    df = pd.read_csv(path, dtype=str).fillna("")
    for c in MANUAL_COLUMNS:
        if c not in df:
            df[c] = ""
    rows, rejected = [], []
    retrieved = pd.Timestamp(os.path.getmtime(path), unit="s", tz="UTC").isoformat(timespec="seconds")
    m = cfg.ms
    for i, r in df.iterrows():
        label = f"{os.path.basename(path)} row {i + 2}"
        day, issue = validate_event_date(r["Date"], now)
        if day is None:
            rejected.append(f"{label}: {issue}")
            continue
        if not r["Event"].strip():
            rejected.append(f"{label}: missing Event name")
            continue
        status = r["Date Status"].strip().capitalize() or "Unverified"
        note = r["Notes"]
        if status not in STATUSES:
            note = f"{note} [unrecognised status {r['Date Status']!r} treated as Unverified]".strip()
            status = "Unverified"
        url = r["Source URL"].strip()
        if status == "Confirmed" and not re.match(r"https?://", url):
            status = "Unverified"
            note = f"{note} [marked Confirmed but no source URL - downgraded to Unverified]".strip()
        cat = r["Category"].strip()
        if cat not in CATEGORIES:
            note = f"{note} [unknown category {cat!r}]".strip() if cat else note
            cat = "Other"
        tick = r["Ticker"].strip().upper() or "MARKET"
        scope = "Economic" if tick in ("MARKET", "MACRO") else "Company"
        rows.append(_row(r["Event"].strip(), day, _norm_time(r["Time"]), cat, scope, tick, status, r["Source"].strip() or "manual entry",
                         url, retrieved, note, now, m.event_horizon_days, m.event_recent_days))
    return rows, rejected


# --------------------------------------------------------------------------------------------- official calendars
def fetch_fred_release_dates(release_id: int, cfg: ResearchConfig, now: Optional[pd.Timestamp] = None) -> dict:
    """Scheduled release dates (needs FRED_API_KEY). Validates the release name before trusting the dates."""
    if not cfg.fred_api_key:
        raise DataSourceError("FRED_API_KEY not set - FRED release calendar unavailable")
    spec = FRED_RELEASES[release_id]
    now = pd.Timestamp(now if now is not None else utc_now())
    meta = http_get(f"{FRED_API}/release", params={"release_id": release_id, "api_key": cfg.fred_api_key, "file_type": "json"},
                    timeout=cfg.http_timeout, retries=cfg.http_retries).json()
    name = (meta.get("releases") or [{}])[0].get("name", "")
    if spec["name_contains"] not in name.lower():
        raise DataSourceError(f"FRED release {release_id} is named {name!r}, expected it to contain {spec['name_contains']!r}; refusing to use it")
    start = pd.Timestamp(now).tz_convert(ET).date().isoformat()
    js = http_get(f"{FRED_API}/release/dates", params={"release_id": release_id, "api_key": cfg.fred_api_key, "file_type": "json",
                  "realtime_start": start, "realtime_end": "9999-12-31", "include_release_dates_with_no_data": "true", "sort_order": "asc"},
                  timeout=cfg.http_timeout, retries=cfg.http_retries).json()
    dates = [d["date"] for d in js.get("release_dates", []) if d.get("date")]
    return {"release_id": release_id, "release_name": name, "dates": dates, "url": f"https://fred.stlouisfed.org/releases/calendar"}


def parse_fomc_calendar_html(html: str) -> List[dict]:
    """Parse the Fed's FOMC calendar page. Returns [] if the (assumed) layout is not found - callers must treat [] as failure.

    Assumed layout (could change without notice): per-year sections headed '<year> FOMC Meetings', each meeting being a
    'fomc-meeting__month' element followed by a 'fomc-meeting__date' element ('28-29', '29-30*', 'Apr/May' + '30-1').
    """
    out = []
    heads = list(re.finditer(r"(20\d{2})\s+FOMC\s+Meetings", html))
    months = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
    for k, h in enumerate(heads):
        year = int(h.group(1))
        end = heads[k + 1].start() if k + 1 < len(heads) else len(html)
        seg = html[h.end():end]
        for mm in re.finditer(r"fomc-meeting__month[^>]*>\s*(?:<strong>)?\s*([A-Za-z/\.]+)\s*(?:</strong>)?\s*</div>\s*"
                              r"<div[^>]*fomc-meeting__date[^>]*>\s*([^<]+?)\s*</div>", seg, flags=re.S):
            mon_txt, date_txt = mm.group(1).strip(), mm.group(2).strip()
            mons = [months.get(x.strip(".")[:3].lower()) for x in mon_txt.split("/")]
            days = [int(x) for x in re.findall(r"\d+", date_txt)]
            if not days or None in mons or "unscheduled" in date_txt.lower() and len(days) == 0:
                continue
            try:
                if len(mons) == 2 and len(days) == 2:
                    start, endd = pd.Timestamp(year, mons[0], days[0]), pd.Timestamp(year, mons[1], days[1])
                elif len(days) == 2:
                    start, endd = pd.Timestamp(year, mons[0], days[0]), pd.Timestamp(year, mons[0], days[1])
                else:
                    start = endd = pd.Timestamp(year, mons[0], days[0])
            except ValueError:
                continue
            if endd < start:
                continue
            out.append({"start": start.date().isoformat(), "end": endd.date().isoformat(), "sep": "*" in date_txt,
                        "unscheduled": "unscheduled" in date_txt.lower()})
    return out


def fetch_fomc_calendar(cfg: ResearchConfig) -> dict:
    r = http_get(FOMC_URL, timeout=cfg.http_timeout, retries=cfg.http_retries, headers={"User-Agent": cfg.sec_user_agent or "research-pipeline"})
    meetings = parse_fomc_calendar_html(r.text)
    if not meetings:
        raise DataSourceError("FOMC calendar page fetched but no meetings could be parsed (page layout may have changed)")
    return {"meetings": meetings, "url": FOMC_URL}


# --------------------------------------------------------------------------------------------- orchestration
def _cached_or_fetch(store: DataStore, name: str, ttl: float, fetch: Callable[[], dict]) -> Tuple[dict, dict]:
    """(payload, info). info: retrieved_utc, from_cache, stale, error. Raises only if nothing at all is available."""
    hit = store.cached_json("events", name, max_age_hours=ttl)
    if hit is not None:
        return hit[0], {"retrieved_utc": hit[1]["retrieved_utc"], "from_cache": True, "stale": False, "error": ""}
    try:
        payload = fetch()
        store.save_raw_json("events", name, "calendar", payload)
        return payload, {"retrieved_utc": utc_now().isoformat(timespec="seconds"), "from_cache": False, "stale": False, "error": ""}
    except Exception as e:
        old = store.cached_json("events", name, max_age_hours=None)
        if old is not None:
            return old[0], {"retrieved_utc": old[1]["retrieved_utc"], "from_cache": True, "stale": True,
                            "error": f"{type(e).__name__}: {str(e)[:160]}"}
        raise


def get_event_calendar(ticker: str, cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor, *,
                       earnings: Optional[pd.DataFrame] = None, sec_events: Optional[pd.DataFrame] = None,
                       news: Optional[pd.DataFrame] = None, close: Optional[pd.Series] = None, manual_path: Optional[str] = None,
                       now: Optional[pd.Timestamp] = None, fred_fetcher: Callable = fetch_fred_release_dates,
                       fomc_fetcher: Callable = fetch_fomc_calendar) -> dict:
    """Assemble the calendar. Returns {'events': DataFrame, 'coverage': DataFrame, 'notes': [...], 'reaction': dict, 'rejected': [...]}.

    Never raises: every source failure becomes a monitor record plus a coverage row.
    """
    now = pd.Timestamp(now if now is not None else utc_now())      # storage.utc_now() is a datetime, not a Timestamp
    now = now if now.tzinfo else now.tz_localize("UTC")
    m, ttl = cfg.ms, cfg.ms.event_cache_hours
    rows: List[dict] = []
    cov: Dict[str, dict] = {}
    retrieved_now = now.isoformat(timespec="seconds")

    # ---- company earnings (reuses the already-fetched yfinance table; no extra download)
    stats = earnings_reaction_stats(earnings, close, now) if close is not None else {"n": 0}
    e_rows = earnings_events(ticker, earnings, retrieved_now, now, cfg, stats)
    rows += e_rows
    up_e = [r for r in e_rows if r["Timing"] in ("Upcoming", "Today", "Beyond horizon")]
    cov["Company earnings date"] = {"Source": "Yahoo Finance (yfinance), third-party",
        "Status": (f"{len(up_e)} upcoming (estimated)" if up_e else "no upcoming date returned") if earnings is not None and len(earnings) else "UNAVAILABLE (source returned nothing / failed)"}

    # ---- recent company filings & headlines (already fetched)
    c_rows = recent_company_events(ticker, sec_events, news, retrieved_now, now, cfg)
    rows += c_rows
    n_sec = sum(1 for r in c_rows if r["Source"] == "SEC EDGAR")
    cov["Corporate announcements (recent filings)"] = {"Source": "SEC EDGAR",
        "Status": f"{n_sec} filing(s) in last {m.event_recent_days} days" if sec_events is not None and len(sec_events) else "UNAVAILABLE (no SEC data this run)"}
    cov["Major company news (recent headlines)"] = {"Source": "Yahoo Finance (yfinance), unverified",
        "Status": f"{len(c_rows) - n_sec} unverified headline(s)" if news is not None and len(news) else "UNAVAILABLE (no headlines this run)"}

    # ---- FRED release calendar
    fred_total, fred_err = 0, []
    for rid, spec in FRED_RELEASES.items():
        ds = f"MS Events: FRED release calendar {rid} ({spec['category']})"
        try:
            payload, info = _cached_or_fetch(store, f"calendar_FRED_{rid}", ttl, lambda rid=rid: fred_fetcher(rid, cfg, now))
            n_this = 0
            for dstr in payload["dates"]:
                day, issue = validate_event_date(dstr, now)
                if day is None:
                    continue
                rows.append(_row(spec["event"], day, "", spec["category"], "Economic", "MARKET", "Confirmed",
                                 "FRED release calendar (St. Louis Fed; agency schedule)", payload.get("url", ""), info["retrieved_utc"],
                                 "schedule republished by FRED - verify on the agency site"
                                 + ("; STALE CACHE (live refresh failed)" if info["stale"] else ""), now, m.event_horizon_days, m.event_recent_days))
                n_this += 1
            fred_total += n_this
            monitor.add(dataset=ds, source="FRED release/dates" + (" (cache)" if info["from_cache"] else ""), retrieved_utc=info["retrieved_utc"],
                        latest_observation=max(payload["dates"]) if payload["dates"] else None, frequency="Schedule (updated by agency)",
                        delay_class="Latest macro observation", quality_status="WARN" if info["stale"] else "OK",
                        error_status=info["error"] or "none", from_cache=info["from_cache"], note="scheduled dates, not outcomes")
        except Exception as e:
            fred_err.append(f"{type(e).__name__}: {str(e)[:120]}")
            if "API_KEY" in str(e):                    # one root cause for every release: record it once
                monitor.add_failure("MS Events: FRED release calendar", "FRED release/dates", f"{type(e).__name__}: {str(e)[:200]}", "Schedule")
                break
            monitor.add_failure(ds, "FRED release/dates", f"{type(e).__name__}: {str(e)[:200]}", "Schedule")
    for label, cats in (("CPI / inflation release", ("Inflation data (CPI/PCE)",)), ("Employment report", ("Employment report",)), ("GDP release", ("GDP release",))):
        got = [r for r in rows if r["Category"] in cats and r["Scope"] == "Economic" and r["Timing"] in ("Upcoming", "Today", "Beyond horizon")]
        cov[label] = {"Source": "FRED release calendar", "Status": f"{len(got)} scheduled date(s)" if got or not fred_err else f"UNAVAILABLE ({fred_err[0]})"}
        if not got and not fred_err:
            cov[label]["Status"] = "0 scheduled dates returned"

    # ---- FOMC
    try:
        payload, info = _cached_or_fetch(store, "calendar_FOMC", ttl, lambda: fomc_fetcher(cfg))
        n_f = 0
        for mt in payload["meetings"]:
            day, _issue = validate_event_date(mt["end"], now)
            if day is None:
                continue
            rows.append(_row("FOMC meeting - policy decision day" + (" (unscheduled)" if mt.get("unscheduled") else "")
                             + (" (with projections)" if mt.get("sep") else ""), day, "", "Central bank (FOMC)", "Economic", "MARKET",
                             "Confirmed", "Federal Reserve FOMC calendar", payload.get("url", FOMC_URL), info["retrieved_utc"],
                             f"meeting {mt['start']} to {mt['end']}; statement time not parsed"
                             + ("; STALE CACHE (live refresh failed)" if info["stale"] else ""), now, m.event_horizon_days, m.event_recent_days))
            n_f += 1
        monitor.add(dataset="MS Events: FOMC calendar", source="federalreserve.gov" + (" (cache)" if info["from_cache"] else ""),
                    retrieved_utc=info["retrieved_utc"], latest_observation=max(x["end"] for x in payload["meetings"]),
                    frequency="Schedule (annual)", delay_class="Latest macro observation", quality_status="WARN" if info["stale"] else "OK",
                    error_status=info["error"] or "none", from_cache=info["from_cache"], note="parsed from an HTML page; layout may change")
        up_f = [r for r in rows if r["Category"] == "Central bank (FOMC)" and r["Timing"] in ("Upcoming", "Today", "Beyond horizon")]
        cov["FOMC meeting / rate decision"] = {"Source": "federalreserve.gov", "Status": f"{len(up_f)} upcoming meeting date(s)"}
    except Exception as e:
        monitor.add_failure("MS Events: FOMC calendar", "federalreserve.gov", f"{type(e).__name__}: {str(e)[:200]}", "Schedule")
        cov["FOMC meeting / rate decision"] = {"Source": "federalreserve.gov", "Status": f"UNAVAILABLE ({type(e).__name__}: {str(e)[:100]})"}

    # ---- manual calendar (the only route for calls, guidance, investor days, regulatory dates, Treasury events)
    man_rows, rejected = load_manual_calendar(manual_path or "", now, cfg)
    rows += man_rows
    if manual_path and man_rows is not None and (rejected or man_rows):
        monitor.add(dataset="MS Events: manual calendar CSV", source=str(manual_path), retrieved_utc=retrieved_now,
                    latest_observation=str(max((r["Date"] for r in man_rows), default="")) or None, frequency="Manual",
                    delay_class="Delayed", quality_status="WARN", error_status=("; ".join(rejected)[:300] if rejected else "none"),
                    note="researcher-entered; only rows with a source URL can be Confirmed")
    manual_cats = {"Earnings call": "Earnings conference call", "Company guidance": "Guidance update", "Investor event": "Investor event",
                   "Regulatory development": "Regulatory development", "Treasury event": "Treasury-related event"}
    for cat, label in manual_cats.items():
        got = [r for r in man_rows if r["Category"] == cat and r["Timing"] in ("Upcoming", "Today", "Beyond horizon")]
        cov[label] = {"Source": "manual calendar CSV only (no free automated feed)",
                      "Status": f"{len(got)} manually entered date(s)" if got else "NOT COLLECTED AUTOMATICALLY - none entered in config/event_calendar.csv"}

    # ---- combine, de-duplicate, filter
    ev = pd.DataFrame(rows, columns=EVENT_COLUMNS)
    notes: List[str] = []
    if len(ev):
        rank = {"Confirmed": 0, "Estimated": 1, "Unverified": 2}
        ev["_r"] = ev["Date status"].map(rank)
        ev = ev.sort_values(["Date", "_r"]).drop_duplicates(subset=["Event", "Date", "Ticker"], keep="first")
        # a confirmed upcoming earnings date supersedes estimated ones for the same ticker within +/-45 days
        conf = ev[(ev["Category"] == "Earnings release") & (ev["Date status"] == "Confirmed") & ev["Timing"].isin(["Upcoming", "Today", "Beyond horizon"])]
        if len(conf):
            drop = []
            for i, r in ev[(ev["Category"] == "Earnings release") & (ev["Date status"] != "Confirmed") & ev["Timing"].isin(["Upcoming", "Today", "Beyond horizon"])].iterrows():
                if any(abs((pd.Timestamp(r["Date"]) - pd.Timestamp(c)).days) <= 45 and t == r["Ticker"] for c, t in zip(conf["Date"], conf["Ticker"])):
                    drop.append(i)
            if drop:
                notes.append(f"{len(drop)} estimated earnings date(s) superseded by a confirmed manual entry")
                ev = ev.drop(index=drop)
        n_old = int((ev["Timing"] == "Older").sum())
        ev = ev[ev["Timing"] != "Older"].drop(columns="_r")
        if n_old:
            notes.append(f"{n_old} event(s) older than {m.event_recent_days} days omitted")
        ev = ev.sort_values(["Date", "Scope"]).reset_index(drop=True)
    else:
        ev = pd.DataFrame(columns=EVENT_COLUMNS)

    coverage = pd.DataFrame([{"Component": k, **v} for k, v in cov.items()])
    n_gap = int(coverage["Status"].str.contains("UNAVAILABLE|NOT COLLECTED").sum()) if len(coverage) else 0
    up = ev[ev["Timing"].isin(["Upcoming", "Today"])] if len(ev) else ev
    notes.insert(0, (f"Event calendar is INCOMPLETE: {n_gap} of {len(coverage)} component(s) unavailable or not collected automatically. "
                     "A missing event in this table does not mean no event is scheduled.") if n_gap else
                 "All configured calendar components returned data; this is still not an exhaustive list of everything that can move the price.")
    if rejected:
        notes.append(f"{len(rejected)} manual calendar row(s) rejected: " + " | ".join(rejected[:4]))
    if len(up) == 0:
        notes.append(f"No upcoming events within {m.event_horizon_days} days were retrieved.")
    return {"events": ev, "coverage": coverage, "notes": notes, "reaction": stats, "rejected": rejected}
