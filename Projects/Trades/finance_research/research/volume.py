"""Institutional Activity & Volume Research.

These are *descriptive* price-volume statistics. They do NOT identify market participants and do NOT prove
institutional buying or selling. Flagged rows are "unusual activity / elevated participation" to investigate.
"""
from __future__ import annotations

from typing import Dict

import numpy as np
import pandas as pd


def relative_volume(volume: pd.Series, window: int = 20) -> pd.DataFrame:
    """RVOL = Volume_t / mean(Volume_{t-window..t-1}).

    The baseline EXCLUDES the current bar (shift(1)) so a spike cannot dilute its own benchmark.
    Zero/missing baselines give NaN (not inf, not 0).
    """
    vol = volume.astype(float)
    avg = vol.shift(1).rolling(window, min_periods=window).mean()
    rvol = vol / avg.where(avg > 0)
    return pd.DataFrame({"Volume": vol, f"AvgVol{window}": avg, "RVOL": rvol})


def classify_rvol(rvol: pd.Series, thresholds: Dict[str, float]) -> pd.Series:
    """Label each bar with the highest threshold reached ('' if below all)."""
    order = sorted(thresholds.items(), key=lambda kv: kv[1])
    out = pd.Series("", index=rvol.index, dtype=object)
    for name, level in order:
        out[rvol >= level] = name
    out[rvol.isna()] = "n/a"
    return out


def price_volume_table(df: pd.DataFrame, window: int, thresholds: Dict[str, float], flag_level: str,
                       large_move_pct: float, low_volume_rvol: float) -> pd.DataFrame:
    """Per-day table with return, volume change, RVOL and descriptive price-volume category."""
    close = df["Close"] if "Adj Close" not in df or df["Adj Close"].isna().all() else df["Adj Close"]
    t = relative_volume(df["Volume"], window)
    t["Return %"] = close.pct_change(fill_method=None) * 100
    t["Volume change %"] = df["Volume"].astype(float).pct_change(fill_method=None) * 100
    t["Close"] = df["Close"]
    t["RVOL level"] = classify_rvol(t["RVOL"], thresholds)
    hi = t["RVOL"] >= thresholds[flag_level]
    cat = pd.Series("", index=t.index, dtype=object)
    cat[hi & (t["Return %"] > 0)] = "High-volume up day"
    cat[hi & (t["Return %"] < 0)] = "High-volume down day"
    cat[hi & (t["Return %"] == 0)] = "High-volume flat day"
    cat[(t["Return %"].abs() >= large_move_pct) & (t["RVOL"] < low_volume_rvol)] = "Large move on low relative volume"
    t["Price-volume observation"] = cat
    return t


def anomaly_table(pv: pd.DataFrame) -> pd.DataFrame:
    a = pv[pv["Price-volume observation"] != ""].copy()
    return a[["Close", "Return %", "Volume", "RVOL", "RVOL level", "Volume change %", "Price-volume observation"]]


def on_balance_volume(close: pd.Series, volume: pd.Series) -> pd.Series:
    """OBV: cumulative volume signed by close-to-close direction (flat close adds 0). NaN closes add 0 but are not filled."""
    direction = np.sign(close.diff())
    signed = (direction * volume.astype(float)).fillna(0.0)
    return signed.cumsum().rename("OBV")


def money_flow_multiplier(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """CLV = ((C-L)-(H-C))/(H-L). Zero-range candles (H==L) or missing OHLC -> NaN (contribute 0 to flow, flagged)."""
    rng = (high - low)
    clv = ((close - low) - (high - close)) / rng.where(rng > 0)
    return clv.clip(-1, 1).rename("CLV")


def accumulation_distribution(df: pd.DataFrame) -> pd.DataFrame:
    clv = money_flow_multiplier(df["High"], df["Low"], df["Close"])
    flow = (clv * df["Volume"].astype(float)).fillna(0.0)
    return pd.DataFrame({"CLV": clv, "MoneyFlowVolume": flow, "ADL": flow.cumsum(),
                         "ZeroRangeOrMissing": clv.isna()})


def chaikin_money_flow(df: pd.DataFrame, window: int = 20) -> pd.Series:
    """CMF = sum(MFV, n) / sum(Volume, n). Window with zero volume -> NaN."""
    ad = accumulation_distribution(df)
    vol = df["Volume"].astype(float)
    den = vol.rolling(window, min_periods=window).sum()
    num = ad["MoneyFlowVolume"].rolling(window, min_periods=window).sum()
    return (num / den.where(den > 0)).rename(f"CMF{window}")


def volume_summary(pv: pd.DataFrame, obv: pd.Series, cmf: pd.Series, close: pd.Series, flag_level: str,
                   thresholds: Dict[str, float], lookback: int = 60) -> pd.DataFrame:
    """Compact summary of unusual-volume observations (wording is deliberately non-conclusive)."""
    flagged = pv[pv["RVOL"] >= thresholds[flag_level]]
    recent = flagged[flagged.index >= pv.index.max() - pd.Timedelta(days=int(lookback * 1.5))]
    last_rvol = pv["RVOL"].dropna()
    items = {
        f"Observations with RVOL >= {thresholds[flag_level]} ({flag_level})": len(flagged),
        f"...of which in last ~{lookback} trading days": len(recent),
        "High-volume up days (all history)": int((pv["Price-volume observation"] == "High-volume up day").sum()),
        "High-volume down days (all history)": int((pv["Price-volume observation"] == "High-volume down day").sum()),
        "Large moves on low relative volume": int((pv["Price-volume observation"] == "Large move on low relative volume").sum()),
        "Latest RVOL": float(last_rvol.iloc[-1]) if len(last_rvol) else np.nan,
        "Latest RVOL date": last_rvol.index[-1].date() if len(last_rvol) else None,
        "Max RVOL (all history)": float(last_rvol.max()) if len(last_rvol) else np.nan,
        "Latest CMF": float(cmf.dropna().iloc[-1]) if cmf.notna().any() else np.nan,
        "OBV change over last 20 bars": float(obv.iloc[-1] - obv.iloc[-21]) if len(obv) > 21 else np.nan,
        "Price change over last 20 bars %": float((close.dropna().iloc[-1] / close.dropna().iloc[-21] - 1) * 100) if close.notna().sum() > 21 else np.nan,
    }
    return pd.DataFrame({"Value": items})
