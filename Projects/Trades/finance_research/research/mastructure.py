"""Moving-average structure: position, slope, ordering and crossover history. Descriptive only.

* Averages are simple moving averages of Close over ``w`` bars (``min_periods=w``: no value until a full window exists).
* Slope = % change of the average over ``lookback`` bars. 'Relatively flat' = |slope| below ``flat_sigma`` x the price's own
  daily volatility scaled to the look-back (so the band adapts to quiet vs. volatile instruments).
* A crossover is a sign change of (fast - slow). It only counts as *established* after the new ordering persisted for
  ``min_hold`` bars (whipsaw filter). Forward returns after each historical cross are shown ONLY to demonstrate how
  inconsistent single crossovers have been - they are not a signal.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Sequence, Tuple

import numpy as np
import pandas as pd

RISING, FALLING, FLAT = "Rising", "Falling", "Relatively flat"

METHODOLOGY = (
    "Simple moving averages of Close. Slope is the % change of each average over the look-back, classed rising/falling/"
    "relatively flat against a volatility-scaled band. Ordering compares each faster average with each slower one. "
    "Crossovers are sign changes of (fast - slow) that persisted for a minimum number of bars; later bars show what price "
    "did afterwards purely to illustrate how mixed single crossovers have been. A crossover is never treated as a forecast.")


def sma_frame(close: pd.Series, windows: Iterable[int]) -> pd.DataFrame:
    close = close.sort_index()
    return pd.DataFrame({f"SMA{w}": close.rolling(w, min_periods=w).mean() for w in windows})


def ma_table(close: pd.Series, windows: Sequence[int], lookback: int = 20, flat_sigma: float = 0.25) -> pd.DataFrame:
    """Latest price vs each average, % distance, slope and a rising/falling/flat label."""
    close = close.dropna().sort_index()
    ma = sma_frame(close, windows)
    last = float(close.iloc[-1])
    sigma = float(close.pct_change().tail(60).std(ddof=1)) if len(close) > 5 else np.nan
    band = flat_sigma * sigma * np.sqrt(lookback) * 100 if sigma == sigma else np.nan
    rows = []
    for w in windows:
        s = ma[f"SMA{w}"].dropna()
        if s.empty:
            rows.append({"Average": f"SMA{w}", "Window": w, "Latest": np.nan, "Price vs average": "n/a (insufficient history)",
                         "Distance %": np.nan, f"Slope % ({lookback} bars)": np.nan, "Slope label": "n/a", "Flat band (+/- %)": band,
                         "Bars of history": int(close.shape[0])})
            continue
        v = float(s.iloc[-1])
        slope = (v / float(s.iloc[-1 - lookback]) - 1) * 100 if len(s) > lookback else np.nan
        label = "n/a" if slope != slope or band != band else (RISING if slope > band else FALLING if slope < -band else FLAT)
        rows.append({"Average": f"SMA{w}", "Window": w, "Latest": v, "Price vs average": "Above" if last > v else "Below" if last < v else "At",
                     "Distance %": (last / v - 1) * 100, f"Slope % ({lookback} bars)": slope, "Slope label": label,
                     "Flat band (+/- %)": band, "Bars of history": int(close.shape[0])})
    out = pd.DataFrame(rows).set_index("Average")
    out.attrs["as_of"] = close.index[-1]
    return out


def ordering(close: pd.Series, windows: Sequence[int]) -> dict:
    """Relationship between faster and slower averages (fast above/below slow, spread %) and the overall ordering."""
    ma = sma_frame(close.dropna(), windows)
    latest = {w: ma[f"SMA{w}"].dropna().iloc[-1] for w in windows if ma[f"SMA{w}"].notna().any()}
    ws = sorted(latest)
    pairs = []
    for i, f in enumerate(ws):
        for s in ws[i + 1:]:
            pairs.append({"Fast": f"SMA{f}", "Slow": f"SMA{s}", "Fast vs slow": "Above" if latest[f] > latest[s] else "Below",
                          "Spread %": (latest[f] / latest[s] - 1) * 100})
    pair_df = pd.DataFrame(pairs)
    vals = [latest[w] for w in ws]
    if len(ws) < 2:
        state = "Insufficient history for ordering"
    elif all(vals[i] > vals[i + 1] for i in range(len(vals) - 1)):
        state = "Fully aligned: faster averages above slower ones"
    elif all(vals[i] < vals[i + 1] for i in range(len(vals) - 1)):
        state = "Fully aligned: faster averages below slower ones"
    else:
        state = "Mixed ordering (averages are not in monotonic order)"
    return {"pairs": pair_df, "state": state, "available": ws}


def find_crossovers(close: pd.Series, fast: int, slow: int, min_hold: int = 3, fwd_horizons=(20, 60)) -> pd.DataFrame:
    """Historical crossings of SMA(fast) and SMA(slow)."""
    close = close.dropna().sort_index()
    f, s = close.rolling(fast, min_periods=fast).mean(), close.rolling(slow, min_periods=slow).mean()
    diff = (f - s).dropna()
    cols = ["Date", "Pair", "Event", "Conventional label", "Close", "Bars held", "Status"] + [f"Close change after {h} bars %" for h in fwd_horizons]
    if len(diff) < 2:
        return pd.DataFrame(columns=cols)
    sign = np.sign(diff).replace(0, np.nan).ffill()
    chg = sign.ne(sign.shift(1)) & sign.shift(1).notna()
    rows = []
    n = len(close)
    for d in diff.index[chg.values]:
        i = close.index.get_loc(d)
        new_sign = sign.loc[d]
        held = 0
        for j in range(i, n):
            sj = sign.get(close.index[j], np.nan)
            if sj == new_sign:
                held += 1
            else:
                break
        still_on = (i + held) >= n
        established = held >= min_hold
        up = new_sign > 0
        label = ""
        if (fast, slow) == (50, 200):
            label = "Golden cross" if up else "Death cross"
        row = {"Date": d.date(), "Pair": f"SMA{fast}/SMA{slow}", "Event": f"SMA{fast} crossed {'above' if up else 'below'} SMA{slow}",
               "Conventional label": label, "Close": float(close.loc[d]), "Bars held": held,
               "Status": "Established" if established else ("Recent - persistence not yet established" if still_on else "Reversed quickly (whipsaw)")}
        for h in fwd_horizons:
            row[f"Close change after {h} bars %"] = (close.iloc[i + h] / close.iloc[i] - 1) * 100 if i + h < n else np.nan
        rows.append(row)
    return pd.DataFrame(rows, columns=cols)


def all_crossovers(close: pd.Series, pairs: Sequence[Tuple[int, int]], min_hold: int = 3) -> pd.DataFrame:
    parts = [find_crossovers(close, f, s, min_hold) for f, s in pairs]
    parts = [p for p in parts if len(p)]
    if not parts:
        return pd.DataFrame(columns=["Date", "Pair", "Event", "Conventional label", "Close", "Bars held", "Status"])
    return pd.concat(parts).sort_values("Date", ascending=False).reset_index(drop=True)


def crossover_reliability(cross: pd.DataFrame, close: pd.Series = None, horizon: int = 60) -> pd.DataFrame:
    """How mixed have established crossings been? Counts, median later change and share positive, with sample sizes.

    When ``close`` is given, the same statistics for EVERY bar are appended as a baseline row: in a market that mostly rose
    (or fell) most windows are positive (negative) whether or not a cross occurred, so crossings only mean something relative
    to that baseline - and with small samples, rarely even then.
    """
    col = f"Close change after {horizon} bars %"
    if cross.empty or col not in cross:
        return pd.DataFrame()
    est = cross[cross["Status"] == "Established"]
    rows = []
    for (pair, up), g in est.assign(Up=est["Event"].str.contains("above")).groupby(["Pair", "Up"]):
        v = g[col].dropna()
        rows.append({"Pair": pair, "Direction": "fast above slow" if up else "fast below slow", "Established crossings": len(g),
                     f"With {horizon}-bar follow-up": len(v), f"Median change after {horizon} bars %": v.median() if len(v) else np.nan,
                     f"Share positive after {horizon} bars": (v > 0).mean() if len(v) else np.nan})
    if close is not None:
        c = close.dropna().sort_index()
        base = (c.shift(-horizon) / c - 1).dropna() * 100
        if len(base):
            rows.append({"Pair": "BASELINE: every bar", "Direction": "no crossover condition", "Established crossings": np.nan,
                         f"With {horizon}-bar follow-up": len(base), f"Median change after {horizon} bars %": base.median(),
                         f"Share positive after {horizon} bars": (base > 0).mean()})
    out = pd.DataFrame(rows)
    for c in ("Established crossings", f"With {horizon}-bar follow-up"):
        if c in out:
            out[c] = out[c].astype("Int64")
    return out


def interpret(table: pd.DataFrame, order: dict, cross: pd.DataFrame, as_of, lookback: int = 20, recent_bars: int = 60,
              n_bars: int = None) -> dict:
    """Plain-language, non-predictive reading of the overall MA structure plus any internal disagreement."""
    valid = table[table["Latest"].notna()]
    notes, conflicts = [], []
    if valid.empty:
        return {"summary": "No moving average could be computed (insufficient history).", "notes": [], "conflicts": [], "n_above": 0, "n_valid": 0}
    n_above = int((valid["Price vs average"] == "Above").sum())
    n_valid = len(valid)
    slopes = valid["Slope label"].value_counts().to_dict()
    where = "above all" if n_above == n_valid else "below all" if n_above == 0 else f"above {n_above} of"
    notes.append(f"Latest close is {where} {n_valid} available averages (as of {pd.Timestamp(as_of).date()}).")
    short = valid[valid["Window"] <= 50]
    long_ = valid[valid["Window"] >= 100]
    if len(short) and len(long_):
        s_lab, l_lab = short["Slope label"].mode().iloc[0], long_["Slope label"].mode().iloc[0]
        notes.append(f"Shorter averages (<=50 bars) are mostly {s_lab.lower()}; longer averages (>=100 bars) are mostly {l_lab.lower()}.")
        if {s_lab, l_lab} == {RISING, FALLING}:
            conflicts.append("shorter and longer moving averages are sloping in opposite directions")
        above_long = (long_["Price vs average"] == "Above").all()
        below_long = (long_["Price vs average"] == "Below").all()
        if above_long and (short["Price vs average"] == "Below").any():
            conflicts.append("price is above the longer averages but below at least one shorter average")
        if below_long and (short["Price vs average"] == "Above").any():
            conflicts.append("price is below the longer averages but above at least one shorter average")
        if above_long and short["Slope label"].eq(FALLING).any():
            conflicts.append("price is above the longer averages while a shorter average is falling")
        if below_long and short["Slope label"].eq(RISING).any():
            conflicts.append("price is below the longer averages while a shorter average is rising")
    notes.append(f"Ordering: {order['state'].lower()}.")
    if "Mixed" in order["state"]:
        conflicts.append("moving-average ordering is mixed (not monotonic)")
    if len(cross):
        cut = pd.Timestamp(as_of) - pd.Timedelta(days=int(recent_bars * 1.5))
        rec = cross[pd.to_datetime(cross["Date"]) >= cut]
        if len(rec):
            notes.append(f"{len(rec)} crossover event(s) in roughly the last {recent_bars} bars (latest: {rec.iloc[0]['Event']} on {rec.iloc[0]['Date']}, "
                         f"status: {rec.iloc[0]['Status'].lower()}). A single crossover is not sufficient evidence of what price does next.")
        else:
            notes.append(f"No crossover in roughly the last {recent_bars} bars; most recent was {cross.iloc[0]['Event']} on {cross.iloc[0]['Date']}.")
    else:
        notes.append("No crossover events found for the configured pairs in the available history.")
    summary = " ".join(notes[:2]) + (" The averages do not point the same way (see conflicts)." if conflicts else "")
    return {"summary": summary, "notes": notes, "conflicts": conflicts, "n_above": n_above, "n_valid": n_valid, "slopes": slopes}
