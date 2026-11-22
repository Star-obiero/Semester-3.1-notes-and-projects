"""Returns, risk, trend, benchmark and correlation analytics.

All functions operate on *date-indexed, chronologically sorted* pandas objects. Missing prices stay NaN
(they are never treated as zero); returns use ``pct_change(fill_method=None)`` so gaps do not create fake returns.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd


# ------------------------------------------------------------------------------- returns
def simple_returns(prices: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    return prices.sort_index().pct_change(fill_method=None)


def cumulative_returns(returns: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    """(1+r).cumprod()-1, starting from the first valid return of each column."""
    return (1 + returns).cumprod(skipna=True) - 1


def normalize_prices(prices: pd.DataFrame, base: float = 1.0) -> pd.DataFrame:
    """Rebase every column to `base` at its *first valid observation* (label-based, not positional)."""
    first = prices.apply(lambda s: s.dropna().iloc[0] if s.notna().any() else np.nan)
    return prices.div(first) * base


def performance_table(prices: pd.DataFrame, periods_per_year: int, rf_annual: float = 0.0) -> pd.DataFrame:
    """Per-asset performance & risk metrics on the asset's own valid history.

    Annualisation assumptions (documented): geometric CAGR = (P_end/P_start)^(ppy/n_returns) - 1;
    volatility = std(daily) * sqrt(ppy); Sharpe = (CAGR - rf) / annual vol (rf default 0).
    """
    rows = {}
    for col in prices.columns:
        p = prices[col].dropna()
        if len(p) < 3:
            rows[col] = {k: np.nan for k in ["Start", "End", "Obs", "Total return %", "CAGR %", "Mean daily %", "Best day %",
                                              "Worst day %", "Ann. vol %", "Downside vol %", "Max drawdown %", "Sharpe", "Sortino"]}
            continue
        r = p.pct_change().dropna()
        n = len(r)
        total = p.iloc[-1] / p.iloc[0] - 1
        cagr = (p.iloc[-1] / p.iloc[0]) ** (periods_per_year / n) - 1
        vol = r.std(ddof=1) * np.sqrt(periods_per_year)
        dvol = downside_volatility(r, periods_per_year)
        mdd = max_drawdown(p)["max_drawdown"]
        rows[col] = {"Start": p.index[0].date(), "End": p.index[-1].date(), "Obs": len(p),
                     "Total return %": total * 100, "CAGR %": cagr * 100, "Mean daily %": r.mean() * 100,
                     "Best day %": r.max() * 100, "Worst day %": r.min() * 100, "Ann. vol %": vol * 100,
                     "Downside vol %": dvol * 100, "Max drawdown %": mdd * 100,
                     "Sharpe": (cagr - rf_annual) / vol if vol > 0 else np.nan,
                     "Sortino": (cagr - rf_annual) / dvol if dvol and dvol > 0 else np.nan}
    return pd.DataFrame(rows).T


# ------------------------------------------------------------------------------- risk
def annualized_volatility(returns: pd.Series, periods_per_year: int) -> float:
    return float(returns.dropna().std(ddof=1) * np.sqrt(periods_per_year))


def downside_volatility(returns: pd.Series, periods_per_year: int, mar: float = 0.0) -> float:
    """Downside deviation vs minimum acceptable return (default 0): sqrt(mean(min(r-mar,0)^2)) over ALL observations."""
    r = returns.dropna()
    if r.empty:
        return float("nan")
    return float(np.sqrt((np.minimum(r - mar, 0) ** 2).mean()) * np.sqrt(periods_per_year))


def rolling_volatility(returns: pd.DataFrame | pd.Series, window: int, periods_per_year: int):
    return returns.rolling(window, min_periods=window).std(ddof=1) * np.sqrt(periods_per_year)


def drawdown_series(prices: pd.Series) -> pd.Series:
    p = prices.dropna()
    return p / p.cummax() - 1


def max_drawdown(prices: pd.Series) -> dict:
    p = prices.dropna()
    if p.empty:
        return {"max_drawdown": np.nan, "peak": None, "trough": None, "recovery": None}
    dd = drawdown_series(p)
    trough = dd.idxmin()
    peak = p.loc[:trough].idxmax()
    after = p.loc[trough:]
    rec = after[after >= p.loc[peak]]
    return {"max_drawdown": float(dd.min()), "peak": peak, "trough": trough, "recovery": rec.index[0] if len(rec) else None}


# ------------------------------------------------------------------------------- trend
def moving_averages(price: pd.Series, windows: Iterable[int]) -> pd.DataFrame:
    return pd.DataFrame({f"SMA{w}": price.rolling(w, min_periods=w).mean() for w in windows})


def rolling_returns(prices: pd.DataFrame | pd.Series, window: int):
    return prices.pct_change(window, fill_method=None)


def trend_snapshot(price: pd.Series, windows: Iterable[int]) -> pd.DataFrame:
    """Descriptive position of price vs each SMA (not a signal)."""
    ma = moving_averages(price, windows)
    last = price.dropna().iloc[-1]
    rows = []
    for c in ma.columns:
        v = ma[c].dropna()
        rows.append({"Indicator": c, "Latest": v.iloc[-1] if len(v) else np.nan,
                     "Price vs MA %": (last / v.iloc[-1] - 1) * 100 if len(v) else np.nan,
                     "Slope (20-period, %)": (v.iloc[-1] / v.iloc[-21] - 1) * 100 if len(v) > 21 else np.nan})
    return pd.DataFrame(rows).set_index("Indicator")


# ------------------------------------------------------------------------------- benchmark & correlation
def align(a: pd.Series, b: pd.Series) -> pd.DataFrame:
    return pd.concat([a, b], axis=1, join="inner").dropna()


def benchmark_comparison(asset_px: pd.Series, bench_px: pd.Series, corr_window: int, vol_window: int, ppy: int) -> dict:
    """Align by date (inner join), then compute cumulative performance, relative performance, correlations, vols."""
    both = align(asset_px.rename("asset"), bench_px.rename("bench"))
    if len(both) < 3:
        return {"ok": False, "reason": "fewer than 3 overlapping observations"}
    rets = both.pct_change().dropna()
    cum = (1 + rets).cumprod() - 1
    rel = (1 + cum["asset"]) / (1 + cum["bench"]) - 1
    return {"ok": True, "prices": both, "returns": rets, "cumulative": cum, "relative": rel,
            "correlation": float(rets["asset"].corr(rets["bench"])),
            "rolling_corr": rets["asset"].rolling(corr_window, min_periods=corr_window).corr(rets["bench"]),
            "rolling_vol": rolling_volatility(rets, vol_window, ppy),
            "vol_asset": annualized_volatility(rets["asset"], ppy), "vol_bench": annualized_volatility(rets["bench"], ppy),
            "beta": float(rets["asset"].cov(rets["bench"]) / rets["bench"].var()) if rets["bench"].var() > 0 else np.nan,
            "start": both.index[0], "end": both.index[-1]}


def correlation_matrix(returns: pd.DataFrame, min_periods: int = 30) -> pd.DataFrame:
    """Pairwise-complete Pearson correlation of aligned *returns* (never raw price levels)."""
    return returns.corr(min_periods=min_periods)


def high_correlation_pairs(corr: pd.DataFrame, threshold: float) -> pd.DataFrame:
    rows = []
    cols = list(corr.columns)
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            v = corr.loc[a, b]
            if pd.notna(v) and abs(v) >= threshold:
                rows.append({"Asset A": a, "Asset B": b, "Correlation": v})
    return pd.DataFrame(rows, columns=["Asset A", "Asset B", "Correlation"]).sort_values("Correlation", ascending=False, key=abs)


def rolling_correlation(a: pd.Series, b: pd.Series, window: int) -> pd.Series:
    both = pd.concat([a, b], axis=1, join="inner")
    return both.iloc[:, 0].rolling(window, min_periods=window).corr(both.iloc[:, 1])


def rolling_correlation_to(returns: pd.DataFrame, target: str, window: int) -> pd.DataFrame:
    return pd.DataFrame({c: returns[c].rolling(window, min_periods=window).corr(returns[target])
                         for c in returns.columns if c != target})
