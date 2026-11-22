"""Valuation research: sourced multiples + a transparent DCF driven by USER ASSUMPTIONS.

Intrinsic-value outputs are model results under stated assumptions, not predictions of future market prices.
"""
from __future__ import annotations

from typing import Dict, Optional

import numpy as np
import pandas as pd

from .fundamentals import add_derived, ttm


def _last(s: pd.Series):
    s = s.dropna()
    return (s.iloc[-1], s.index[-1]) if len(s) else (np.nan, None)


def valuation_metrics(price: float, price_date, res: dict, forward_eps: Optional[float] = None) -> pd.DataFrame:
    """Each row: metric, value, formula/inputs, and an explicit reason when unavailable."""
    rows = []

    def add(name, val, how, why=""):
        rows.append({"Metric": name, "Value": val, "Inputs / formula": how, "Unavailable because": "" if pd.notna(val) else why})

    if not res.get("ok"):
        return pd.DataFrame([{"Metric": "ALL", "Value": np.nan, "Inputs / formula": "", "Unavailable because": "fundamentals not retrieved"}])
    parsed = res["parsed"]
    q = add_derived(parsed["quarterly"])
    sh = parsed["shares"]
    shares = sh[0] if sh else np.nan
    mcap = price * shares if pd.notna(price) and pd.notna(shares) else np.nan
    eps_ttm, _ = _last(res["ttm"]["EPS (diluted)"])
    rev_ttm, _ = _last(res["ttm"]["Revenue"])
    fcf_ttm, _ = _last(res["ttm"]["Free cash flow"])
    ebitda_ttm, _ = _last(res["ttm"]["EBITDA"])
    equity, _ = _last(q["Total equity"]) if "Total equity" in q else (np.nan, None)
    debt, _ = _last(q["Total debt"])
    cash, _ = _last(q["Cash & equivalents"]) if "Cash & equivalents" in q else (np.nan, None)
    ev = mcap + debt - cash if all(pd.notna(x) for x in (mcap, debt, cash)) else np.nan

    add("Price used", price, f"latest close on {price_date}", "no price")
    add("Shares outstanding (cover page)", shares, f"dei:EntityCommonStockSharesOutstanding as of {sh[1].date() if sh else 'n/a'}", "not in filing facts")
    add("Market cap", mcap, "price x shares outstanding", "price or shares missing")
    add("P/E (TTM)", price / eps_ttm if pd.notna(eps_ttm) and eps_ttm > 0 else np.nan, "price / TTM diluted EPS (4 contiguous quarters)", "TTM EPS missing or <= 0")
    add("Forward P/E", price / forward_eps if forward_eps and forward_eps > 0 else np.nan,
        "price / forward EPS estimate (third-party analyst consensus)", "no legitimate forward EPS source retrieved")
    add("Price-to-sales (TTM)", mcap / rev_ttm if pd.notna(mcap) and pd.notna(rev_ttm) and rev_ttm > 0 else np.nan, "market cap / TTM revenue", "market cap or TTM revenue missing")
    add("Price-to-book", mcap / equity if pd.notna(mcap) and pd.notna(equity) and equity > 0 else np.nan, "market cap / latest total equity", "equity missing or <= 0")
    add("Enterprise value", ev, "market cap + total debt - cash", "market cap, debt or cash missing (debt components are not always tagged)")
    add("EV/EBITDA (TTM)", ev / ebitda_ttm if pd.notna(ev) and pd.notna(ebitda_ttm) and ebitda_ttm > 0 else np.nan,
        "EV / (TTM operating income + D&A)", "EV or EBITDA inputs missing")
    add("Free cash flow yield (TTM)", fcf_ttm / mcap * 100 if pd.notna(fcf_ttm) and pd.notna(mcap) and mcap > 0 else np.nan,
        "TTM (operating cash flow - capex) / market cap, %", "FCF or market cap missing")
    return pd.DataFrame(rows).set_index("Metric")


def historical_pe(price: pd.Series, res: dict) -> pd.Series:
    """P/E using the first close on/after each quarter's *filing* date (avoids look-ahead from period-end dates)."""
    if not res.get("ok"):
        return pd.Series(dtype=float)
    eps = res["ttm"]["EPS (diluted)"].dropna()
    meta = res["parsed"]["meta_q"]
    out = {}
    p = price.dropna()
    for end, v in eps.items():
        if v <= 0 or end not in meta.index:
            continue
        filed = pd.Timestamp(meta.loc[end, "filed"])
        px = p[p.index >= filed]
        if len(px):
            out[px.index[0]] = px.iloc[0] / v
    return pd.Series(out, dtype=float, name="P/E (TTM, at filing date)").sort_index()


def peer_table(results: Dict[str, dict], prices: Dict[str, float]) -> pd.DataFrame:
    """Side-by-side latest-quarter profitability/valuation for user-chosen peers (NOT an industry classification)."""
    rows = {}
    for t, res in results.items():
        if not res.get("ok"):
            rows[t] = {"Status": "fundamentals unavailable"}
            continue
        q = add_derived(res["parsed"]["quarterly"])
        last = q.iloc[-1]
        eps_ttm, _ = _last(res["ttm"]["EPS (diluted)"])
        rev_ttm, _ = _last(res["ttm"]["Revenue"])
        fcf_ttm, _ = _last(res["ttm"]["Free cash flow"])
        sh = res["parsed"]["shares"]
        mcap = prices.get(t, np.nan) * sh[0] if sh and pd.notna(prices.get(t, np.nan)) else np.nan
        rows[t] = {"Period end": q.index[-1].date(), "Gross margin %": last.get("Gross margin %"),
                   "Operating margin %": last.get("Operating margin %"), "Net margin %": last.get("Net margin %"),
                   "Debt-to-equity": last.get("Debt-to-equity"),
                   "P/E (TTM)": prices.get(t, np.nan) / eps_ttm if pd.notna(eps_ttm) and eps_ttm > 0 else np.nan,
                   "P/S (TTM)": mcap / rev_ttm if pd.notna(mcap) and pd.notna(rev_ttm) and rev_ttm > 0 else np.nan,
                   "FCF yield %": fcf_ttm / mcap * 100 if pd.notna(fcf_ttm) and pd.notna(mcap) else np.nan, "Status": "ok"}
    return pd.DataFrame(rows).T


def dcf_value(base_fcf: float, growth: float, years: int, discount: float, terminal_growth: float,
              net_debt: float, shares: float) -> dict:
    if discount <= terminal_growth:
        return {"ok": False, "reason": "discount rate must exceed terminal growth"}
    fcfs = [base_fcf * (1 + growth) ** t for t in range(1, years + 1)]
    pv = sum(f / (1 + discount) ** t for t, f in enumerate(fcfs, 1))
    tv = fcfs[-1] * (1 + terminal_growth) / (discount - terminal_growth)
    pv_tv = tv / (1 + discount) ** years
    ev = pv + pv_tv
    eq = ev - net_debt
    return {"ok": True, "fcfs": fcfs, "pv_fcf": pv, "pv_terminal": pv_tv, "enterprise_value": ev, "equity_value": eq,
            "per_share": eq / shares if shares and shares > 0 else np.nan, "terminal_share": pv_tv / ev if ev else np.nan}


def run_dcf(res: dict, price: float, assumptions: dict) -> dict:
    """Scenarios + sensitivity. Sourced inputs (TTM FCF, debt, cash, shares) are separated from user assumptions."""
    if not res.get("ok"):
        return {"ok": False, "reason": "fundamentals not retrieved"}
    q = add_derived(res["parsed"]["quarterly"])
    base_fcf, fcf_date = _last(res["ttm"]["Free cash flow"])
    debt, _ = _last(q["Total debt"])
    cash, _ = _last(q["Cash & equivalents"]) if "Cash & equivalents" in q else (np.nan, None)
    sh = res["parsed"]["shares"]
    shares = sh[0] if sh else np.nan
    if pd.isna(base_fcf) or base_fcf <= 0:
        return {"ok": False, "reason": f"TTM free cash flow unavailable or non-positive ({base_fcf}); a FCF-based DCF is not meaningful"}
    if pd.isna(shares):
        return {"ok": False, "reason": "shares outstanding unavailable"}
    net_debt = (debt if pd.notna(debt) else 0.0) - (cash if pd.notna(cash) else 0.0)
    nd_note = "" if pd.notna(debt) and pd.notna(cash) else "WARNING: debt and/or cash not available; missing component treated as 0 for net debt ONLY in this DCF (flagged)"
    a = assumptions
    sourced = pd.DataFrame({"Value": {"TTM free cash flow": base_fcf, "Total debt": debt, "Cash": cash, "Net debt used": net_debt,
                                      "Shares outstanding": shares, "Current price": price}}).rename_axis("SOURCED INPUT")
    assumed = pd.DataFrame({"Value": {"Projection years": a["projection_years"], "Discount rate": a["discount_rate"],
                                      "Terminal growth": a["terminal_growth"], **{f"FCF growth - {k}": v for k, v in a["scenarios"].items()}}}
                           ).rename_axis("USER ASSUMPTION")
    scen = {}
    for name, g in a["scenarios"].items():
        r = dcf_value(base_fcf, g, a["projection_years"], a["discount_rate"], a["terminal_growth"], net_debt, shares)
        scen[name] = r
    table = pd.DataFrame({k: {"FCF growth": a["scenarios"][k], "Intrinsic value / share": v.get("per_share"),
                              "vs. price %": (v["per_share"] / price - 1) * 100 if v.get("ok") and price else np.nan,
                              "Terminal value share of EV": v.get("terminal_share")} for k, v in scen.items()}).T
    base_name = "base" if "base" in a["scenarios"] else list(a["scenarios"])[0]
    grid = pd.DataFrame(index=pd.Index(a["sensitivity_discount_rates"], name="discount rate"),
                        columns=pd.Index(a["sensitivity_terminal_growth"], name="terminal growth"), dtype=float)
    for d in grid.index:
        for tg in grid.columns:
            r = dcf_value(base_fcf, a["scenarios"][base_name], a["projection_years"], d, tg, net_debt, shares)
            grid.loc[d, tg] = r.get("per_share", np.nan) if r["ok"] else np.nan
    return {"ok": True, "sourced": sourced, "assumed": assumed, "scenarios": table, "sensitivity": grid,
            "sensitivity_scenario": base_name, "note": nd_note}
