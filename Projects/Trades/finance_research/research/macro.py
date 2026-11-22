"""Macro data from FRED (API if key present, else public CSV endpoint). Release dates need an API key."""
from __future__ import annotations

import io
from typing import Dict

import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .http import DataSourceError, http_get
from .storage import DataStore, utc_now

FRED_API = "https://api.stlouisfed.org/fred"
FRED_CSV = "https://fred.stlouisfed.org/graph/fredgraph.csv"


def fetch_fred_series(series_id: str, cfg: ResearchConfig) -> (pd.Series, dict):
    meta = {"release_note": "release date unavailable without FRED API key", "last_updated": None}
    if cfg.fred_api_key:
        r = http_get(f"{FRED_API}/series/observations", params={"series_id": series_id, "api_key": cfg.fred_api_key,
                     "file_type": "json", "observation_start": cfg.start_date}, timeout=cfg.http_timeout, retries=cfg.http_retries)
        obs = r.json().get("observations", [])
        s = pd.Series({pd.Timestamp(o["date"]): pd.to_numeric(o["value"], errors="coerce") for o in obs}, dtype=float)
        try:
            m = http_get(f"{FRED_API}/series", params={"series_id": series_id, "api_key": cfg.fred_api_key, "file_type": "json"},
                         timeout=cfg.http_timeout, retries=cfg.http_retries).json()["seriess"][0]
            meta.update(last_updated=m.get("last_updated"), release_note="FRED series last_updated (vendor timestamp)")
        except Exception as e:
            meta["release_note"] = f"series metadata failed: {type(e).__name__}"
    else:
        r = http_get(FRED_CSV, params={"id": series_id, "cosd": cfg.start_date}, timeout=cfg.http_timeout, retries=cfg.http_retries)
        df = pd.read_csv(io.StringIO(r.text))
        if df.shape[1] < 2:
            raise DataSourceError("unexpected FRED CSV layout")
        s = pd.Series(pd.to_numeric(df.iloc[:, 1], errors="coerce").values, index=pd.to_datetime(df.iloc[:, 0]), dtype=float)
    s.name = series_id
    s = s.sort_index()
    if s.dropna().empty:
        raise DataSourceError("series has no numeric observations")
    return s, meta


def get_macro(cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor, fetcher=fetch_fred_series,
              source_label: str = "FRED") -> Dict[str, pd.Series]:
    out: Dict[str, pd.Series] = {}
    for sid, spec in cfg.macro_series.items():
        ds = f"Macro: {sid}"
        cached = store.cached_frame("macro", sid, max_age_hours=cfg.cache_hours["macro"])
        try:
            if cached is not None:
                df, m = cached
                s = df.iloc[:, 0].dropna()
                src, retrieved, fc, lu = f"{source_label} (cache)", m["retrieved_utc"], True, None
            else:
                s, meta = fetcher(sid, cfg)
                store.save_raw_frame("macro", sid, source_label.split()[0].lower(), s.to_frame(sid), note=meta.get("release_note", ""))
                src, retrieved, fc, lu = source_label, utc_now().isoformat(timespec="seconds"), False, meta.get("last_updated")
            s = s.dropna()
            out[sid] = s
            monitor.add(dataset=ds, source=src, retrieved_utc=str(retrieved), latest_observation=str(s.index.max().date()),
                        reporting_period=str(s.index.max().date()), publication_date=lu,
                        frequency=spec.get("freq", ""), delay_class="Latest macro observation",
                        quality_status="OK", from_cache=fc,
                        note="" if lu else "release/publication date not available (needs FRED API key)")
        except Exception as e:
            stale = store.stale_fallback_frame("macro", sid)
            if stale is not None:
                s = stale[0].iloc[:, 0].dropna()
                out[sid] = s
                monitor.add(dataset=ds, source=f"{source_label} (stale cache)", retrieved_utc=stale[1]["retrieved_utc"],
                            latest_observation=str(s.index.max().date()), frequency=spec.get("freq", ""),
                            delay_class="Latest macro observation", quality_status="WARN",
                            error_status=f"live retrieval failed: {str(e)[:150]}", from_cache=True)
            else:
                monitor.add_failure(ds, source_label, f"{type(e).__name__}: {str(e)[:200]}", spec.get("freq", ""))
    return out


def macro_summary(macro: Dict[str, pd.Series], cfg: ResearchConfig, monitor: FreshnessMonitor, sp500: pd.Series = None) -> pd.DataFrame:
    rows = []
    for sid, spec in cfg.macro_series.items():
        s = macro.get(sid)
        rec = next((r for r in monitor.records if r.dataset == f"Macro: {sid}"), None)
        if s is None or len(s) == 0:
            rows.append({"Indicator": spec["label"], "Latest value": None, "Previous value": None, "Change": None,
                         "Change %": None, "Observation date": None, "Source": "UNAVAILABLE", "Release/publication": None})
            continue
        last, prev = s.iloc[-1], (s.iloc[-2] if len(s) > 1 else float("nan"))
        rows.append({"Indicator": spec["label"], "Latest value": last, "Previous value": prev, "Change": last - prev,
                     "Change %": (last / prev - 1) * 100 if prev else None,
                     "Observation date": s.index[-1].date(), "Source": f"FRED:{sid}" + (" (cache)" if rec and rec.from_cache else ""),
                     "Release/publication": rec.publication_date if rec and rec.publication_date else "n/a"})
    if sp500 is not None and len(sp500.dropna()) > 1:
        sp = sp500.dropna()
        rows.append({"Indicator": "S&P 500 (benchmark series used here)", "Latest value": sp.iloc[-1], "Previous value": sp.iloc[-2],
                     "Change": sp.iloc[-1] - sp.iloc[-2], "Change %": (sp.iloc[-1] / sp.iloc[-2] - 1) * 100,
                     "Observation date": sp.index[-1].date(), "Source": "price provider", "Release/publication": "n/a"})
    return pd.DataFrame(rows)


def yoy_change(s: pd.Series, periods: int = 12) -> pd.Series:
    """Year-over-year % change for level series (monthly -> 12)."""
    return (s / s.shift(periods) - 1) * 100
