"""Historical support / resistance ZONES (areas of past price interaction - never guaranteed barriers).

Method (reproduced for the user via ``METHODOLOGY``):
1. Candidate points: ATR-filtered swing highs and swing lows inside the look-back (see ``structure.find_swings``).
2. Clustering: points are sorted by price and grouped greedily. A point joins the open cluster if it is within
   ``tol_atr`` x (typical ATR% x price) of the previous point AND the cluster stays narrower than ``max_width_atr`` ATRs
   (volatility-adjusted distance; the width cap stops chains of ever-higher points from becoming one huge zone).
3. Zone edges = lowest/highest member price, padded by ``pad_atr`` ATRs, so even an isolated swing is a band, not a line.
4. Interactions: every bar whose High-Low range overlaps the zone is a contact; contacts separated by fewer than
   ``touch_gap`` bars form one *touch episode*. Each finished episode is classified by what happened next:
   'reaction' (a CLOSE >= ``reaction_atr`` ATRs back away from the zone within ``reaction_bars`` before any close-through), 'close-through' (a close beyond the far edge by >= ``break_atr`` ATRs) or 'inconclusive/pending'.
5. Strength labels are purely historical-interaction labels (see ``strength``) - they say how often price reacted
   here before, not that it will again.
"""
from __future__ import annotations

from typing import List, Optional

import numpy as np
import pandas as pd

from .structure import atr, find_swings

METHODOLOGY = (
    "Zones are built from ATR-filtered swing highs/lows in the look-back window, clustered by volatility-adjusted "
    "distance (ATR units), padded by a fraction of ATR and widened to include every member swing. Touches are counted as "
    "separate episodes of price overlapping the zone; each episode is labelled reaction / close-through / inconclusive "
    "from what price did over the following bars. 'Stronger' means more past touches with more past reactions - it "
    "describes history only. Zones can and do fail; price can pass through, stall inside or ignore any of them.")

ZONE_COLUMNS = ["Zone", "Role vs latest close", "Lower", "Upper", "Midpoint", "Width %", "Swing points", "Touch episodes",
                "Reactions", "Close-throughs", "Inconclusive/pending", "Reaction rate", "First observed", "Last touched",
                "Bars since last touch", "Interaction strength", "Distance to nearest edge", "Distance %", "Distance (ATR)",
                "Latest close", "As of"]


def _touch_episodes(low: np.ndarray, high: np.ndarray, lower: float, upper: float, gap: int) -> List[tuple]:
    inside = (low <= upper) & (high >= lower) & np.isfinite(low) & np.isfinite(high)
    eps, start, last = [], None, None
    for i in np.flatnonzero(inside):
        if start is None:
            start = last = i
        elif i - last <= gap:        # contacts closer than `gap` bars belong to the same episode
            last = i
        else:
            eps.append((start, last))
            start = last = i
    if start is not None:
        eps.append((start, last))
    return eps


def _judge_episode(d: pd.DataFrame, a: np.ndarray, s: int, e: int, lower: float, upper: float, *, reaction_atr: float,
                   reaction_bars: int, break_atr: float) -> str:
    """'reaction' | 'close-through' | 'inconclusive' | 'pending' for one touch episode."""
    close, lo, hi = d["Close"].to_numpy(float), d["Low"].to_numpy(float), d["High"].to_numpy(float)
    ref = close[s - 1] if s > 0 and np.isfinite(close[s - 1]) else np.nan
    from_below = (ref < lower) if np.isfinite(ref) else (close[s] <= (lower + upper) / 2)
    from_above = (ref > upper) if np.isfinite(ref) else False
    if not from_below and not from_above:                       # was already inside before the episode -> use first close
        from_below = close[s] <= (lower + upper) / 2
        from_above = not from_below
    a_e = a[e] if np.isfinite(a[e]) else np.nan
    if not np.isfinite(a_e):
        return "inconclusive"
    end_scan = min(len(d) - 1, e + reaction_bars)
    for j in range(s, end_scan + 1):
        # closes (not intrabar extremes) decide, so one wide-range bar cannot fake a reaction or a break
        if from_below:
            if close[j] > upper + break_atr * a_e:
                return "close-through"
            if close[j] <= lower - reaction_atr * a_e:
                return "reaction"
        else:
            if close[j] < lower - break_atr * a_e:
                return "close-through"
            if close[j] >= upper + reaction_atr * a_e:
                return "reaction"
    return "pending" if e + reaction_bars > len(d) - 1 else "inconclusive"


def strength_label(touches: int, reactions: int, rate: float, strong=(3, 2, 0.5), moderate=(2, 1)) -> str:
    if touches >= strong[0] and reactions >= strong[1] and rate >= strong[2]:
        return "Stronger historical interaction"
    if touches >= moderate[0] and reactions >= moderate[1]:
        return "Moderate historical interaction"
    return "Weaker / isolated interaction"


def support_resistance_zones(df: pd.DataFrame, *, lookback: int = 500, order: int = 5, min_move_atr: float = 1.0, atr_n: int = 14,
                             tol_atr: float = 0.75, max_width_atr: float = 2.0, pad_atr: float = 0.25, touch_gap: int = 5,
                             reaction_atr: float = 1.5, reaction_bars: int = 10, break_atr: float = 0.5,
                             strong=(3, 2, 0.5), moderate=(2, 1)) -> pd.DataFrame:
    """All candidate zones in the look-back, sorted by distance from the latest close. Empty frame if evidence is thin."""
    df = df.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if len(df) < max(2 * order + 1, atr_n + 2):
        return pd.DataFrame(columns=ZONE_COLUMNS)
    a_full = atr(df, atr_n)
    d = df.iloc[-lookback:]
    a = a_full.reindex(d.index).to_numpy(float)
    close = d["Close"].dropna()
    if close.empty or not np.isfinite(a).any():
        return pd.DataFrame(columns=ZONE_COLUMNS)
    last, asof = float(close.iloc[-1]), close.index[-1]
    atr_pct = float(np.nanmedian(a / d["Close"].to_numpy(float)))     # typical ATR as a share of price in this look-back
    sw = find_swings(df, order, min_move_atr, atr_n)
    sw = sw[sw["date"] >= d.index[0]] if len(sw) else sw
    if sw.empty:
        return pd.DataFrame(columns=ZONE_COLUMNS)

    pts = sw.sort_values("price").reset_index(drop=True)
    clusters, cur = [], [0]
    for k in range(1, len(pts)):
        unit = atr_pct * pts.loc[cur[0], "price"]                       # 1 ATR in price units at this price level
        gap_ok = pts.loc[k, "price"] - pts.loc[cur[-1], "price"] <= tol_atr * unit
        width_ok = pts.loc[k, "price"] - pts.loc[cur[0], "price"] <= max_width_atr * unit
        if gap_ok and width_ok:
            cur.append(k)
        else:
            clusters.append(cur)
            cur = [k]
    clusters.append(cur)

    lowv, highv = d["Low"].to_numpy(float), d["High"].to_numpy(float)
    rows = []
    for idxs in clusters:
        m = pts.loc[idxs]
        unit = atr_pct * float(m["price"].mean())
        lo_, hi_ = float(m["price"].min()) - pad_atr * unit, float(m["price"].max()) + pad_atr * unit
        eps = _touch_episodes(lowv, highv, lo_, hi_, touch_gap)
        verdicts = [_judge_episode(d, a, s, e, lo_, hi_, reaction_atr=reaction_atr, reaction_bars=reaction_bars, break_atr=break_atr)
                    for s, e in eps]
        n_t = len(eps)
        n_r = verdicts.count("reaction")
        n_b = verdicts.count("close-through")
        n_o = n_t - n_r - n_b
        decided = n_r + n_b
        rate = n_r / decided if decided else np.nan
        inside = lo_ <= last <= hi_
        if inside:
            role, dist = "Price inside zone", 0.0
        elif lo_ > last:
            role, dist = "Resistance (above)", lo_ - last
        else:
            role, dist = "Support (below)", last - hi_
        last_touch = d.index[eps[-1][1]] if eps else None
        a_now = float(a_full.dropna().iloc[-1])
        rows.append({
            "Role vs latest close": role, "Lower": lo_, "Upper": hi_, "Midpoint": (lo_ + hi_) / 2,
            "Width %": (hi_ - lo_) / ((lo_ + hi_) / 2) * 100,
            "Swing points": f"{int((m['type'] == 'high').sum())}H/{int((m['type'] == 'low').sum())}L",
            "Touch episodes": n_t, "Reactions": n_r, "Close-throughs": n_b, "Inconclusive/pending": n_o,
            "Reaction rate": rate, "First observed": m["date"].min().date(),
            "Last touched": last_touch.date() if last_touch is not None else None,
            "Bars since last touch": int(len(d) - 1 - eps[-1][1]) if eps else None,
            "Interaction strength": strength_label(n_t, n_r, rate if rate == rate else 0.0, strong, moderate),
            "Distance to nearest edge": dist, "Distance %": dist / last * 100, "Distance (ATR)": dist / a_now if a_now else np.nan,
            "Latest close": last, "As of": asof.date()})
    out = pd.DataFrame(rows).sort_values("Distance to nearest edge").reset_index(drop=True)
    out.insert(0, "Zone", [f"Z{i + 1}" for i in range(len(out))])
    return out[ZONE_COLUMNS]


def select_for_display(zones: pd.DataFrame, per_side: int = 4, max_distance_pct: float = 40.0) -> pd.DataFrame:
    """Nearest zones on each side of price (plus any zone containing price), capped by distance."""
    if zones.empty:
        return zones
    z = zones[zones["Distance %"] <= max_distance_pct]
    parts = [z[z["Role vs latest close"] == "Price inside zone"]]
    for role in ("Resistance (above)", "Support (below)"):
        parts.append(z[z["Role vs latest close"] == role].head(per_side))
    return pd.concat(parts).sort_values("Midpoint", ascending=False).reset_index(drop=True)
