"""Optional third-party data via yfinance: earnings dates, institutional holders, analyst estimates.

These are NOT official sources: coverage and schema vary and any call may fail. Failures are logged, not hidden.
Institutional holdings derive from 13F filings, which are filed up to 45 days after quarter-end (always lagged).
"""
from __future__ import annotations

import pandas as pd

from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .storage import DataStore, utc_now


def _try(monitor: FreshnessMonitor, dataset: str, source: str, fn, note: str, freq: str, delay: str = "Delayed"):
    try:
        out = fn()
        if out is None or (hasattr(out, "empty") and out.empty):
            raise RuntimeError("source returned no data")
        monitor.add(dataset=dataset, source=source, retrieved_utc=utc_now().isoformat(timespec="seconds"),
                    latest_observation=None, frequency=freq, delay_class=delay, quality_status="WARN", note=note)
        return out
    except Exception as e:
        monitor.add_failure(dataset, source, f"{type(e).__name__}: {str(e)[:200]}", freq)
        return None


def get_extras(ticker: str, cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor, ticker_factory=None,
               source_label: str = None) -> dict:
    lab = lambda default: source_label or default

    def tk():
        if ticker_factory:
            return ticker_factory(ticker)
        import yfinance as yf
        return yf.Ticker(ticker)
    out = {}
    out["earnings_dates"] = _try(monitor, f"Earnings calendar: {ticker}", lab("Yahoo Finance (yfinance)"),
                                 lambda: tk().get_earnings_dates(limit=8), "estimates/dates may be provisional; confirm with the company IR page", "Event")
    out["institutional_holders"] = _try(monitor, f"Institutional holders: {ticker}", lab("Yahoo Finance (yfinance, 13F-derived)"),
                                        lambda: tk().institutional_holders, "13F data lags up to ~45 days after quarter-end", "Quarterly", "Historical")
    out["analyst_recommendations"] = _try(monitor, f"Analyst data: {ticker}", lab("Yahoo Finance (yfinance, third-party consensus)"),
                                          lambda: tk().recommendations, "third-party aggregation of analyst opinions; not official", "Monthly")
    def fwd():
        info = tk().info
        v = info.get("forwardEps")
        if v is None:
            raise RuntimeError("forwardEps not provided")
        return pd.DataFrame({"forwardEps": [v]})
    fe = _try(monitor, f"Forward EPS estimate: {ticker}", lab("Yahoo Finance (yfinance info)"), fwd, "single third-party consensus value", "Event")
    out["forward_eps"] = float(fe["forwardEps"].iloc[0]) if fe is not None else None
    return out
