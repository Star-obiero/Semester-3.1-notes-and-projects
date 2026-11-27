"""Price structure: swing highs/lows, higher-high/lower-low sequences and a *descriptive* structure classification.

Everything here describes what a price history DID. Nothing is a forecast, a signal or a recommendation.

Method summary (also shown to the user by ``METHODOLOGY``):
* A swing high (low) is a bar whose High (Low) is the extreme of ``order`` bars on each side. It is only *known* once
  ``order`` further bars exist, so the most recent ``order`` bars can never contain a confirmed swing (``confirmed_on``
  records the first date the swing was knowable - there is no look-ahead in the table).
* A swing is kept only if it differs from the previous opposite swing by at least ``min_move_atr`` ATRs (noise filter).
  Consecutive swings of the same type collapse to the more extreme one so highs and lows alternate.
* Within a window, consecutive swing highs (and lows) are compared. Differences smaller than ``compare_tol_atr`` ATRs are
  "equal". Uptrend structure needs higher highs AND higher lows with no lower high/low; downtrend needs the mirror image;
  all-equal swings give sideways/consolidation; anything else (expanding/contracting/conflicting swings) is reported as
  mixed/transitioning. Too few swings or too many missing bars -> "Insufficient evidence". Nothing is forced.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd

UP, DOWN, SIDEWAYS, MIXED, INSUFFICIENT = ("Uptrend structure", "Downtrend structure", "Sideways/consolidation",
                                           "Mixed or transitioning structure", "Insufficient evidence")
DIRECTION = {UP: 1, DOWN: -1, SIDEWAYS: 0}      # MIXED / INSUFFICIENT have no direction

METHODOLOGY = (
    "Swing highs/lows are fractal pivots (extreme of N bars on each side) filtered by a minimum move measured in ATRs; "
    "they are confirmed only N bars later. Within each window the latest swing highs and lows are compared "
    "(difference smaller than a fraction of ATR = 'equal'). Higher highs + higher lows = uptrend structure, lower highs + "
    "lower lows = downtrend structure, all equal = sideways, conflicting sequences = mixed/transitioning, too few swings "
    "= insufficient evidence. This is a measured description of past prices, not a prediction.")


# --------------------------------------------------------------------------------------------- helpers
def true_range(df: pd.DataFrame) -> pd.Series:
    prev = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(), (df["Low"] - prev).abs()], axis=1).max(axis=1, skipna=False)
    return tr


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    """Wilder-smoothed average true range (price units). NaN until ``n`` valid true ranges exist."""
    return true_range(df).ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def _clean_ohlc(df: pd.DataFrame) -> pd.DataFrame:
    need = ["Open", "High", "Low", "Close"]
    missing = [c for c in need if c not in df]
    if missing:
        raise ValueError(f"price frame lacks columns {missing}")
    out = df.sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out


# --------------------------------------------------------------------------------------------- swings
def find_swings(df: pd.DataFrame, order: int = 5, min_move_atr: float = 1.0, atr_n: int = 14) -> pd.DataFrame:
    """Alternating, ATR-filtered swing highs/lows. Columns: date, type, price, bar, confirmed_on."""
    df = _clean_ohlc(df)
    cols = ["date", "type", "price", "bar", "confirmed_on"]
    n = len(df)
    if n < 2 * order + 1:
        return pd.DataFrame(columns=cols)
    hi, lo = df["High"].to_numpy(float), df["Low"].to_numpy(float)
    a = atr(df, atr_n).to_numpy(float)
    cand = []
    for i in range(order, n - order):
        # plateau rule: strictly beyond every bar on the left, at least equal to every bar on the right
        # -> a run of equal extremes is counted once (at its first bar)
        h, l = hi[i], lo[i]
        if np.isfinite(h):
            left, right = hi[i - order:i], hi[i + 1:i + order + 1]
            if np.isfinite(left).all() and np.isfinite(right).all() and h > left.max() and h >= right.max():
                cand.append((i, "high", h))
        if np.isfinite(l):
            left, right = lo[i - order:i], lo[i + 1:i + order + 1]
            if np.isfinite(left).all() and np.isfinite(right).all() and l < left.min() and l <= right.min():
                cand.append((i, "low", l))
    cand.sort(key=lambda t: (t[0], 0 if t[1] == "high" else 1))
    kept: List[tuple] = []
    for i, typ, price in cand:
        if kept and kept[-1][1] == typ:                      # same type twice in a row -> keep the more extreme
            j, _, p0 = kept[-1]
            if (typ == "high" and price > p0) or (typ == "low" and price < p0):
                kept[-1] = (i, typ, price)
            continue
        if kept:
            move = abs(price - kept[-1][2])
            a_i = a[i]
            if np.isfinite(a_i) and move < min_move_atr * a_i:   # too small relative to current volatility -> noise
                continue
        kept.append((i, typ, price))
    rows = [{"date": df.index[i], "type": t, "price": p, "bar": i,
             "confirmed_on": df.index[min(i + order, n - 1)]} for i, t, p in kept]
    return pd.DataFrame(rows, columns=cols)


# --------------------------------------------------------------------------------------------- classification
def _sequence_counts(prices: List[float], tol: float) -> Dict[str, int]:
    up = dn = eq = 0
    for a_, b_ in zip(prices[:-1], prices[1:]):
        d = b_ - a_
        if d > tol:
            up += 1
        elif d < -tol:
            dn += 1
        else:
            eq += 1
    return {"higher": up, "lower": dn, "equal": eq}


def classify_window(df: pd.DataFrame, window: int, order: int, *, min_move_atr: float = 1.0, compare_tol_atr: float = 0.5,
                    atr_n: int = 14, min_coverage: float = 0.9, max_swings: int = 4) -> dict:
    """Describe the structure of the last ``window`` bars. Always returns a dict (never raises on thin data)."""
    df = _clean_ohlc(df)
    res: dict = {"window": window, "order": order, "classification": INSUFFICIENT, "reason": "", "evidence": [], "contradictions": []}
    if len(df) < window + order:
        res["reason"] = f"only {len(df)} bars available; {window + order} needed"
        return res
    win = df.iloc[-window:]
    cov = float(win["Close"].notna().mean())
    res.update(start=win.index[0], end=win.index[-1], coverage=cov)
    if cov < min_coverage:
        res["reason"] = f"only {cov:.0%} of closes present in the window (need {min_coverage:.0%})"
        return res
    a_now = atr(df, atr_n).dropna()
    if a_now.empty:
        res["reason"] = "ATR unavailable"
        return res
    atr_last = float(a_now.iloc[-1])
    sw = find_swings(df, order, min_move_atr, atr_n)
    sw = sw[sw["date"] >= win.index[0]] if len(sw) else sw
    highs = sw[sw["type"] == "high"].tail(max_swings) if len(sw) else sw
    lows = sw[sw["type"] == "low"].tail(max_swings) if len(sw) else sw
    close = win["Close"].dropna()
    # same definition as window_changes(): change over exactly `window` bars, i.e. from the close just BEFORE the window
    base = df["Close"].iloc[-window - 1]
    ret = float(close.iloc[-1] / (base if np.isfinite(base) else close.iloc[0]) - 1) * 100
    # trend-fit evidence (descriptive): slope of log price and R^2, Kaufman efficiency ratio
    y = np.log(close.to_numpy())
    x = np.arange(len(y), dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    r2 = float(1 - ((y - (slope * x + intercept)) ** 2).sum() / max(((y - y.mean()) ** 2).sum(), 1e-12))
    path = float(np.abs(np.diff(close.to_numpy())).sum())
    eff = float(abs(close.iloc[-1] - close.iloc[0]) / path) if path > 0 else float("nan")
    rng_hi, rng_lo = float(win["High"].max()), float(win["Low"].min())
    pos = (float(close.iloc[-1]) - rng_lo) / (rng_hi - rng_lo) if rng_hi > rng_lo else float("nan")
    res.update(return_pct=ret, slope_pct_per_bar=(np.exp(slope) - 1) * 100, r_squared=r2, efficiency_ratio=eff,
               range_high=rng_hi, range_high_date=win["High"].idxmax(), range_low=rng_lo, range_low_date=win["Low"].idxmin(),
               close_position_in_range=pos, atr=atr_last, atr_pct=atr_last / float(close.iloc[-1]) * 100,
               swing_highs=highs.reset_index(drop=True), swing_lows=lows.reset_index(drop=True))
    if len(highs) < 2 or len(lows) < 2:
        res["reason"] = f"{len(highs)} swing high(s) and {len(lows)} swing low(s) in the window; at least 2 of each are needed"
        res["evidence"].append(res["reason"])
        return res
    # tolerance uses the window's MEDIAN ATR: a single shock bar must not inflate "equal" and turn a crash into "sideways"
    atr_win = a_now.reindex(win.index).dropna()
    tol = compare_tol_atr * (float(atr_win.median()) if len(atr_win) else atr_last)
    hc, lc = _sequence_counts(list(highs["price"]), tol), _sequence_counts(list(lows["price"]), tol)
    res.update(high_sequence=hc, low_sequence=lc)
    hh, lh, eh = hc["higher"], hc["lower"], hc["equal"]
    hl, ll, el = lc["higher"], lc["lower"], lc["equal"]
    if hh >= 1 and hl >= 1 and lh == 0 and ll == 0:
        cls = UP
    elif lh >= 1 and ll >= 1 and hh == 0 and hl == 0:
        cls = DOWN
    elif hh == 0 and lh == 0 and hl == 0 and ll == 0:
        cls = SIDEWAYS
    else:
        cls = MIXED
    # Swings are only confirmed `order` bars later, so the newest extremes are invisible to the sequence above. If price has
    # ALREADY traded through the last confirmed swing low (rising structure) / high (falling structure), the sequence is
    # stale: say so and do not report the old direction as current.
    res["provisional"] = {}
    last_low, last_high = lows.iloc[-1], highs.iloc[-1]
    after_low = win.loc[win.index > last_low["date"], "Low"]
    after_high = win.loc[win.index > last_high["date"], "High"]
    if cls == UP and len(after_low) and float(after_low.min()) < float(last_low["price"]) - tol:
        res["provisional"] = {"type": "low", "level": float(last_low["price"]), "level_date": last_low["date"], "extreme": float(after_low.min()),
                              "extreme_date": after_low.idxmin()}
        res["contradictions"].append(f"price has since traded to {after_low.min():.2f} ({after_low.idxmin().date()}), below the last confirmed swing low "
                                     f"{last_low['price']:.2f} ({last_low['date'].date()}) - that newer low is not yet a confirmed swing, so the rising sequence is stale")
        cls, res["reason"] = MIXED, "last confirmed swing low has since been breached by unconfirmed price action"
    if cls == DOWN and len(after_high) and float(after_high.max()) > float(last_high["price"]) + tol:
        res["provisional"] = {"type": "high", "level": float(last_high["price"]), "level_date": last_high["date"], "extreme": float(after_high.max()),
                              "extreme_date": after_high.idxmax()}
        res["contradictions"].append(f"price has since traded to {after_high.max():.2f} ({after_high.idxmax().date()}), above the last confirmed swing high "
                                     f"{last_high['price']:.2f} ({last_high['date'].date()}) - that newer high is not yet a confirmed swing, so the falling sequence is stale")
        cls, res["reason"] = MIXED, "last confirmed swing high has since been exceeded by unconfirmed price action"
    res["classification"] = cls
    n_cmp = hh + lh + hl + ll
    res["evidence_strength"] = "limited" if max(hh + hl, lh + ll) <= 2 and cls in (UP, DOWN) else ("moderate" if cls in (UP, DOWN) else "n/a")
    res["evidence"] = [f"swing highs: {hh} higher / {lh} lower / {eh} equal (tolerance {tol:.2f} = {compare_tol_atr} x median ATR)",
                       f"swing lows: {hl} higher / {ll} lower / {el} equal",
                       f"window return {ret:+.1f}%; trend-fit R^2 {r2:.2f}; efficiency ratio {eff:.2f}"]
    # contradictions between the swing sequence and simple window statistics
    if cls == UP and ret < 0:
        res["contradictions"].append(f"swing sequence is rising but the net window return is {ret:+.1f}%")
    if cls == DOWN and ret > 0:
        res["contradictions"].append(f"swing sequence is falling but the net window return is {ret:+.1f}%")
    if cls == UP and slope < 0 or cls == DOWN and slope > 0:
        res["contradictions"].append("the log-price trend-fit slope has the opposite sign to the swing sequence")
    if cls == SIDEWAYS and eff == eff and eff > 0.5:
        res["contradictions"].append(f"swings are equal but price moved efficiently in one direction (efficiency {eff:.2f})")
    if cls == MIXED and not res["reason"]:
        if hh and ll and not lh and not hl:
            res["reason"] = "higher highs with lower lows (expanding range)"
        elif lh and hl and not hh and not ll:
            res["reason"] = "lower highs with higher lows (contracting range)"
        else:
            res["reason"] = "swing highs and lows give conflicting sequences"
    if n_cmp == 0 and cls != SIDEWAYS:
        res["classification"], res["reason"] = INSUFFICIENT, "no comparable swings"
    return res


def multi_window_structure(df: pd.DataFrame, windows: Dict[str, int], orders: Dict[str, int], **kw) -> Dict[str, dict]:
    return {name: classify_window(df, n, orders[name], **kw) for name, n in windows.items()}


def window_changes(df: pd.DataFrame, windows: Dict[str, int]) -> pd.DataFrame:
    """Price change, range and momentum over each window (measured values only)."""
    df = _clean_ohlc(df)
    rows = []
    for name, n in windows.items():
        if len(df) <= n:
            rows.append({"Window": name, "Bars": n, "Start": None, "End": None, "Change %": np.nan, "High": np.nan, "Low": np.nan})
            continue
        base = df["Close"].iloc[-n - 1]            # close just before the window -> change over exactly n bars
        end = df["Close"].iloc[-1]
        w = df.iloc[-n:]
        rows.append({"Window": name, "Bars": n, "Start": w.index[0].date(), "End": w.index[-1].date(),
                     "Change %": (end / base - 1) * 100, "High": w["High"].max(), "Low": w["Low"].min(),
                     "Range % of close": (w["High"].max() - w["Low"].min()) / end * 100,
                     "Close position in range": (end - w["Low"].min()) / (w["High"].max() - w["Low"].min())
                     if w["High"].max() > w["Low"].min() else np.nan})
    return pd.DataFrame(rows).set_index("Window")


def relate_windows(results: Dict[str, dict]) -> dict:
    """Is recent behaviour consistent with, or diverging from, the longer-term structure?"""
    names = list(results)
    cls = {k: results[k]["classification"] for k in names}
    known = {k: DIRECTION[v] for k, v in cls.items() if v in DIRECTION}
    rets = {k: results[k].get("return_pct") for k in names if results[k].get("return_pct") is not None}
    ret_txt = ("measured window returns: " + ", ".join(f"{k} {v:+.1f}%" for k, v in rets.items())) if rets else ""
    out = {"classifications": cls, "returns": rets, "label": "", "detail": ""}
    if len(known) < 2:
        out.update(label="Insufficient swing evidence",
                   detail="fewer than two windows have a classifiable swing structure" + (f" ({ret_txt})" if ret_txt else ""))
        return out
    short, long_ = names[0], names[-1]
    if short in known and long_ in known and known[short] != known[long_]:
        out.update(label="Diverging", detail=f"{short}-term structure is '{cls[short]}' while the {long_}-term structure is '{cls[long_]}'")
    elif len(set(known.values())) == 1 and len(known) == len(names):
        out.update(label="Consistent", detail=f"all windows show the same direction ('{cls[names[0]]}')")
    else:
        unclass = [k for k in names if k not in known]
        extra = f"; not classifiable/mixed: {', '.join(f'{k} ({cls[k]})' for k in unclass)}" if unclass else ""
        out.update(label="Mixed", detail="windows do not share one direction" + extra)
    if ret_txt:
        out["detail"] += f" ({ret_txt})"
    return out
