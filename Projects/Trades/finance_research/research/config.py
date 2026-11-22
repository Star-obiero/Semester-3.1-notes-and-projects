"""Configuration for the research pipeline.

Everything a user normally changes lives in ``ResearchConfig``. Secrets are *never* stored here:
they are read from environment variables or an optional local ``.env`` file (git-ignored).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

PERIODS_PER_YEAR = {"1d": 252, "1wk": 52, "1mo": 12}

# Default macro series (FRED ids). Change/extend freely.
DEFAULT_MACRO_SERIES: Dict[str, dict] = {
    "CPIAUCSL": {"label": "CPI (All Urban, SA)", "kind": "level", "freq": "Monthly"},
    "PCEPI": {"label": "PCE Price Index", "kind": "level", "freq": "Monthly"},
    "FEDFUNDS": {"label": "Federal Funds Rate (monthly avg, %)", "kind": "rate", "freq": "Monthly"},
    "DGS2": {"label": "Treasury 2Y yield (%)", "kind": "rate", "freq": "Daily"},
    "DGS10": {"label": "Treasury 10Y yield (%)", "kind": "rate", "freq": "Daily"},
    "UNRATE": {"label": "Unemployment rate (%)", "kind": "rate", "freq": "Monthly"},
    "PAYEMS": {"label": "Nonfarm payrolls (thousands)", "kind": "level", "freq": "Monthly"},
    "GDPC1": {"label": "Real GDP (chained 2017 $bn, SAAR)", "kind": "level", "freq": "Quarterly"},
    "VIXCLS": {"label": "VIX close", "kind": "level", "freq": "Daily"},
}

# Transparent DCF assumptions (USER ASSUMPTIONS - not sourced data).
DEFAULT_DCF = {
    "projection_years": 5,
    "discount_rate": 0.09,
    "terminal_growth": 0.025,
    "scenarios": {  # annual FCF growth per scenario
        "bear": 0.02,
        "base": 0.06,
        "bull": 0.10,
    },
    "sensitivity_discount_rates": [0.07, 0.08, 0.09, 0.10, 0.11],
    "sensitivity_terminal_growth": [0.01, 0.02, 0.025, 0.03, 0.035],
}


@dataclass
class ResearchConfig:
    # ---- instruments -------------------------------------------------------------------
    tickers: List[str] = field(default_factory=lambda: ["AAPL", "BA", "T", "MGM", "AMZN", "IBM", "TSLA", "GOOG"])
    benchmark: str = "^GSPC"                 # Yahoo symbol. Stooq fallback symbol is mapped automatically.
    benchmark_label: str = "sp500"           # column name used for the benchmark (kept from the original notebook)
    selected_ticker: str = "AAPL"            # company for fundamentals / valuation / dashboard
    peer_tickers: Optional[List[str]] = None  # None -> other tickers in `tickers` (NOT an industry classification)

    # ---- history / frequency -----------------------------------------------------------
    start_date: str = "2012-01-01"
    end_date: Optional[str] = None           # None -> latest available
    frequency: str = "1d"                    # '1d', '1wk' or '1mo'

    # ---- analysis windows (in periods of `frequency`) ----------------------------------
    ma_windows: List[int] = field(default_factory=lambda: [20, 50, 200])
    rolling_return_window: int = 63
    vol_window: int = 21
    corr_window: int = 63
    high_corr_threshold: float = 0.7
    risk_free_rate: float = 0.0              # annual; 0 by default (documented assumption)

    # ---- volume research ---------------------------------------------------------------
    rvol_window: int = 20
    rvol_thresholds: Dict[str, float] = field(default_factory=lambda: {"elevated": 1.5, "high": 2.0, "extreme": 3.0})
    rvol_flag_level: str = "high"            # which threshold flags an observation as an anomaly
    large_move_pct: float = 2.0              # |daily return| in % treated as a "large move" in price-volume tables
    low_volume_rvol: float = 0.7
    cmf_window: int = 20

    # ---- data sources / caching --------------------------------------------------------
    data_dir: str = "data"
    price_providers: List[str] = field(default_factory=lambda: ["yahoo", "stooq"])  # tried in order
    cache_hours: Dict[str, float] = field(default_factory=lambda: {
        "prices": 12, "fundamentals": 24 * 7, "macro": 24, "news": 6, "filings": 24})
    force_refresh: bool = False              # True ignores cache freshness (raw snapshots are still never overwritten)
    http_timeout: int = 20
    http_retries: int = 2
    offline_fixtures: bool = False           # TEST ONLY: use synthetic fixtures instead of real sources
    stale_after_business_days: int = 4       # price data older than this is labelled stale

    # ---- optional credentials (loaded from env, never hard-coded) ----------------------
    fred_api_key: Optional[str] = None
    sec_user_agent: Optional[str] = None     # SEC requires 'Name email@example.com'
    alpha_vantage_key: Optional[str] = None  # reserved; not used by default providers

    # ---- macro / valuation -------------------------------------------------------------
    macro_series: Dict[str, dict] = field(default_factory=lambda: dict(DEFAULT_MACRO_SERIES))
    dcf: dict = field(default_factory=lambda: dict(DEFAULT_DCF))

    # ---- optional features -------------------------------------------------------------
    fetch_peer_fundamentals: bool = True
    news_items: int = 25

    # ----------------------------------------------------------------------------------
    @property
    def periods_per_year(self) -> int:
        if self.frequency not in PERIODS_PER_YEAR:
            raise ValueError(f"frequency must be one of {list(PERIODS_PER_YEAR)}")
        return PERIODS_PER_YEAR[self.frequency]

    @property
    def all_symbols(self) -> List[str]:
        out = list(dict.fromkeys(self.tickers))
        if self.benchmark and self.benchmark not in out:
            out.append(self.benchmark)
        return out

    @property
    def peers(self) -> List[str]:
        if self.peer_tickers is not None:
            return [t for t in self.peer_tickers if t != self.selected_ticker]
        return [t for t in self.tickers if t != self.selected_ticker]

    def path(self, *parts: str) -> Path:
        return Path(self.data_dir).joinpath(*parts)

    def validate(self) -> None:
        _ = self.periods_per_year
        if self.selected_ticker not in self.tickers:
            raise ValueError(f"selected_ticker {self.selected_ticker!r} must be in tickers")
        if self.rvol_flag_level not in self.rvol_thresholds:
            raise ValueError("rvol_flag_level must be a key of rvol_thresholds")
        if min(self.ma_windows + [self.vol_window, self.corr_window, self.rvol_window, self.cmf_window]) < 2:
            raise ValueError("all windows must be >= 2")

    def load_secrets(self, env_file: str = ".env") -> "ResearchConfig":
        """Fill credentials from environment variables / a local .env file (never printed)."""
        load_env_file(env_file)
        self.fred_api_key = self.fred_api_key or os.getenv("FRED_API_KEY") or None
        self.sec_user_agent = self.sec_user_agent or os.getenv("SEC_USER_AGENT") or None
        self.alpha_vantage_key = self.alpha_vantage_key or os.getenv("ALPHA_VANTAGE_KEY") or None
        if os.getenv("RESEARCH_OFFLINE_FIXTURES") == "1":
            self.offline_fixtures = True
        if self.offline_fixtures and not self.data_dir.endswith("_SYNTHETIC_TEST"):
            self.data_dir = self.data_dir.rstrip("/\\") + "_SYNTHETIC_TEST"   # never mix synthetic and real data
        return self

    def secrets_status(self) -> Dict[str, str]:
        """Presence only - values are never displayed."""
        return {
            "FRED_API_KEY": "set" if self.fred_api_key else "not set (FRED public CSV used; no release dates)",
            "SEC_USER_AGENT": "set" if self.sec_user_agent else "not set (SEC EDGAR fundamentals/filings disabled)",
            "ALPHA_VANTAGE_KEY": "set" if self.alpha_vantage_key else "not set (unused)",
        }


def load_env_file(path: str = ".env") -> None:
    """Minimal .env reader (KEY=VALUE lines). Existing environment variables win."""
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
