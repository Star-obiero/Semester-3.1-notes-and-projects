"""Price providers. Each returns a DataFrame indexed by date with Open/High/Low/Close/Adj Close/Volume.

Adj Close is NaN (never silently copied from Close) when a provider does not supply it.
"""
from __future__ import annotations

import io
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .http import DataSourceError, http_get
from .storage import DataStore, PRICE_COLS, merge_prices, validate_price_frame

STOOQ_MAP = {"^GSPC": "^spx", "^IXIC": "^ndq", "^DJI": "^dji", "^VIX": "^vix"}


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    df.index.name = "Date"
    for c in PRICE_COLS:
        if c not in df.columns:
            df[c] = np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df[PRICE_COLS].sort_index()


def fetch_yahoo(symbol: str, cfg: ResearchConfig) -> pd.DataFrame:
    """Yahoo Finance via the unofficial `yfinance` package (personal-use data; no SLA; may break)."""
    try:
        import yfinance as yf
    except ImportError as e:  # pragma: no cover
        raise DataSourceError("yfinance not installed") from e
    try:
        df = yf.download(symbol, start=cfg.start_date, end=cfg.end_date, interval=cfg.frequency,
                         auto_adjust=False, progress=False, threads=False)
    except Exception as e:
        raise DataSourceError(f"yfinance error: {type(e).__name__}: {str(e)[:150]}") from e
    if df is None or df.empty:
        raise DataSourceError("yfinance returned no rows")
    return _normalise(df)


def fetch_stooq(symbol: str, cfg: ResearchConfig) -> pd.DataFrame:
    """Stooq end-of-day CSV. No Adjusted Close and split/dividend handling differs from Yahoo."""
    s = STOOQ_MAP.get(symbol, symbol.lower() if symbol.startswith("^") else f"{symbol.lower()}.us")
    interval = {"1d": "d", "1wk": "w", "1mo": "m"}[cfg.frequency]
    r = http_get("https://stooq.com/q/d/l/", params={"s": s, "i": interval}, timeout=cfg.http_timeout, retries=cfg.http_retries)
    text = r.text.strip()
    if not text or text.lower().startswith("no data") or "Date" not in text.splitlines()[0]:
        raise DataSourceError("stooq returned no usable CSV (symbol unknown or access limited)")
    df = pd.read_csv(io.StringIO(text), index_col="Date", parse_dates=True)
    df = _normalise(df)
    start = pd.Timestamp(cfg.start_date)
    df = df[df.index >= start]
    if cfg.end_date:
        df = df[df.index <= pd.Timestamp(cfg.end_date)]
    if df.empty:
        raise DataSourceError("stooq rows all outside requested date range")
    return df


PROVIDERS = {"yahoo": fetch_yahoo, "stooq": fetch_stooq}


def get_prices(symbol: str, cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor,
               providers: Dict = None) -> Tuple[pd.DataFrame, dict]:
    """Return (price_frame, info). Order: fresh cache -> live providers in priority -> labelled stale snapshot.

    Failures are recorded in the monitor and never raised; an empty frame is returned if nothing is available.
    """
    providers = providers or PROVIDERS
    name = f"prices_{symbol}"
    ds = f"Prices: {symbol}"
    ttl = cfg.cache_hours["prices"]
    errors: List[str] = []

    cached = store.cached_frame("prices", symbol, max_age_hours=ttl)
    if cached is not None:
        df, meta = cached
        return _finalize(symbol, df, meta["source"], meta["retrieved_utc"], True, "", cfg, store, monitor, ds, errors, merge=False)

    for pname in cfg.price_providers:
        fn = providers.get(pname)
        if fn is None:
            errors.append(f"{pname}: unknown provider")
            continue
        try:
            df = fn(symbol, cfg)
            ok, problems = validate_price_frame(df)
            if not ok:
                errors.append(f"{pname}: rejected ({'; '.join(problems)})")
                continue
            store.save_raw_frame("prices", symbol, pname, df)
            return _finalize(symbol, df, pname, pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"), False,
                             "; ".join(errors), cfg, store, monitor, ds, errors, merge=True)
        except Exception as e:  # keep going with the next provider
            errors.append(f"{pname}: {type(e).__name__}: {str(e)[:150]}")

    stale = store.stale_fallback_frame("prices", symbol)
    if stale is not None:
        df, meta = stale
        info_note = f"LIVE RETRIEVAL FAILED ({' | '.join(errors)}); showing cached snapshot aged {meta['age_hours']:.0f}h"
        return _finalize(symbol, df, meta["source"], meta["retrieved_utc"], True, info_note, cfg, store, monitor, ds, errors, merge=False)

    monitor.add_failure(ds, "/".join(cfg.price_providers), " | ".join(errors) or "no providers", cfg.frequency)
    return pd.DataFrame(columns=PRICE_COLS), {"symbol": symbol, "ok": False, "errors": errors}


def _finalize(symbol, df, source, retrieved, from_cache, note, cfg, store, monitor, ds, errors, merge):
    df = df.sort_index()
    if merge:
        old = store.load_processed(f"prices_{symbol}")
        merged, revisions = merge_prices(old, df)
        store.save_processed(f"prices_{symbol}", merged)
        if len(revisions):
            rp = store.root / "processed" / f"revisions_{symbol}.csv"
            revisions.to_csv(rp, mode="a", header=not rp.exists(), index=False)
            note = (note + f"; {len(revisions)} restated values logged in {rp.name}").strip("; ")
        df = merged
    latest = df.index.max() if len(df) else None
    delay = monitor.classify_price(latest, cfg.frequency)
    status = "OK" if not errors and not note.startswith("LIVE") else "WARN"
    monitor.add(dataset=ds, source=source + (" (cache)" if from_cache else ""), retrieved_utc=str(retrieved),
                latest_observation=str(latest.date()) if latest is not None else None,
                frequency={"1d": "Daily", "1wk": "Weekly", "1mo": "Monthly"}[cfg.frequency],
                delay_class=delay, quality_status=status,
                error_status="; ".join(errors) if errors else "none", from_cache=from_cache, note=note)
    return df, {"symbol": symbol, "ok": True, "source": source, "from_cache": from_cache, "errors": errors}


def load_all_prices(cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor, providers: Dict = None) -> Dict[str, pd.DataFrame]:
    out = {}
    for sym in cfg.all_symbols:
        df, info = get_prices(sym, cfg, store, monitor, providers)
        if info.get("ok") and len(df):
            out[sym] = df
    return out


def price_series_choice(df: pd.DataFrame) -> Tuple[pd.Series, str]:
    """Series used for return analytics: Adj Close if it has data, else Close (reported explicitly)."""
    if "Adj Close" in df and df["Adj Close"].notna().mean() > 0.9:
        return df["Adj Close"], "Adj Close"
    return df["Close"], "Close (no adjusted series from source)"


def wide(frames: Dict[str, pd.DataFrame], column: str = None) -> pd.DataFrame:
    """Wide frame (dates x symbols). Uses adjusted series by default; missing days stay NaN."""
    cols = {}
    for k, df in frames.items():
        cols[k] = price_series_choice(df)[0] if column is None else df[column]
    return pd.DataFrame(cols).sort_index()
