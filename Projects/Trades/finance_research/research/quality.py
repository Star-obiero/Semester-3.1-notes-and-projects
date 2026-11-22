"""Data Quality Report. Flags issues; never silently deletes observations."""
from __future__ import annotations

from typing import Dict, Tuple

import numpy as np
import pandas as pd

EXPECTED = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]


def quality_report(frames: Dict[str, pd.DataFrame], extreme_move: float = 0.4) -> Tuple[pd.DataFrame, Dict[str, pd.DataFrame]]:
    """Return (summary table, detail tables keyed by symbol)."""
    # cross-sectional calendar: business days where *no* symbol traded are most likely market holidays.
    all_dates = pd.DatetimeIndex(sorted(set().union(*[set(f.index) for f in frames.values()]))) if frames else pd.DatetimeIndex([])
    rows, details = [], {}
    for sym, df in frames.items():
        d = {}
        n = len(df)
        idx = df.index
        close = pd.to_numeric(df.get("Close"), errors="coerce")
        o, h, l = (pd.to_numeric(df.get(c), errors="coerce") for c in ("Open", "High", "Low"))
        vol = pd.to_numeric(df.get("Volume"), errors="coerce")
        price_cols = [c for c in ("Open", "High", "Low", "Close", "Adj Close") if c in df]
        nonpos = (df[price_cols].apply(pd.to_numeric, errors="coerce") <= 0).any(axis=1)
        ohlc_bad = (h < l) | (close > h * 1.0000001) | (close < l * 0.9999999) | (o > h * 1.0000001) | (o < l * 0.9999999)
        ret = close.pct_change(fill_method=None)
        extreme = ret.abs() > extreme_move
        dup_dates = idx.duplicated(keep=False)
        dup_rows = df.duplicated(keep=False)
        # detectable missing trading observations
        bdays = pd.bdate_range(idx.min(), idx.max()) if n else pd.DatetimeIndex([])
        missing_vs_peers = all_dates.difference(idx)
        missing_vs_peers = missing_vs_peers[(missing_vs_peers >= idx.min()) & (missing_vs_peers <= idx.max())] if n else missing_vs_peers
        gaps = pd.Series(idx[1:] - idx[:-1], index=idx[1:]) if n > 1 else pd.Series(dtype="timedelta64[ns]")
        long_gaps = gaps[gaps > pd.Timedelta(days=5)]
        unexpected = [c for c in df.columns if c not in EXPECTED]
        missing_cols = [c for c in EXPECTED if c not in df.columns]
        flags = pd.DataFrame({"nonpositive_price": nonpos, "ohlc_inconsistent": ohlc_bad, "extreme_move": extreme,
                              "duplicate_date": dup_dates, "missing_volume": vol.isna(), "zero_volume": vol.eq(0)}, index=idx)
        details[sym] = flags[flags.any(axis=1)]
        issues = int(nonpos.sum() + ohlc_bad.sum() + dup_dates.sum())
        status = "FAIL" if (issues > 0 and (nonpos.sum() > 0 or dup_dates.sum() > 0)) else ("WARN" if issues or extreme.sum() or len(missing_vs_peers) > 5 or len(long_gaps) else "OK")
        rows.append({
            "Symbol": sym, "Observations": n,
            "First date": idx.min().date() if n else None, "Last date": idx.max().date() if n else None,
            "Date index sorted": bool(idx.is_monotonic_increasing), "Duplicate dates": int(dup_dates.sum()),
            "Duplicate rows": int(dup_rows.sum()),
            "Missing Close": int(close.isna().sum()), "Missing Adj Close": int(df["Adj Close"].isna().sum()) if "Adj Close" in df else n,
            "Missing Volume": int(vol.isna().sum()), "Zero Volume": int(vol.eq(0).sum()),
            "Non-positive prices": int(nonpos.sum()), "OHLC inconsistencies": int(ohlc_bad.sum()),
            f"|Return| > {extreme_move:.0%} (check splits)": int(extreme.sum()),
            "Days missing vs peers": int(len(missing_vs_peers)), "Gaps > 5 calendar days": int(len(long_gaps)),
            "Weekdays w/o obs (incl. holidays)": int(len(bdays.difference(idx))),
            "Unexpected columns": ", ".join(unexpected) or "-", "Missing expected columns": ", ".join(missing_cols) or "-",
            "dtype Close": str(df["Close"].dtype) if "Close" in df else "n/a", "Status": status,
        })
    return pd.DataFrame(rows).set_index("Symbol") if rows else pd.DataFrame(), details


def analysis_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Copy for analytics: non-positive prices are masked to NaN (reported by quality_report, not deleted from raw)."""
    out = df.copy().sort_index()
    out = out[~out.index.duplicated(keep="last")]
    for c in ("Open", "High", "Low", "Close", "Adj Close"):
        if c in out:
            out.loc[out[c] <= 0, c] = np.nan
    return out


def overall_status(summary: pd.DataFrame) -> str:
    if summary.empty:
        return "FAIL (no data)"
    s = set(summary["Status"])
    return "FAIL" if "FAIL" in s else ("WARN" if "WARN" in s else "OK")
