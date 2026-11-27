"""Consolidated research dashboard helpers (descriptive only - no trade decisions or signals)."""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

DISCLAIMER = ("Research support only. Historical statistics and indicators are descriptive, not predictive, and do not "
              "constitute a buy/sell recommendation. CFDs are leveraged products; verify contract terms with your broker.")


def dashboard_summary(ticker: str, d: dict) -> pd.DataFrame:
    """d holds pre-computed values; anything not available is shown as 'unavailable' (never zero)."""
    def fmt(v, f="{:,.2f}", unit=""):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "unavailable"
        return (f.format(v) + unit) if not isinstance(v, str) else v
    rows = [
        ("Ticker", ticker),
        ("Latest available close", fmt(d.get("price"))),
        ("Latest price date", fmt(str(d.get("price_date")) if d.get("price_date") is not None else None)),
        ("Price series used", d.get("price_series", "unavailable")),
        ("Price data class", d.get("delay_class", "unavailable")),
        ("Data freshness (all datasets)", d.get("freshness", "unavailable")),
        ("Total return (period)", fmt(d.get("total_return"), "{:+.1f}", "%")),
        ("Annualized return (CAGR)", fmt(d.get("cagr"), "{:+.1f}", "%")),
        ("Annualized volatility", fmt(d.get("vol"), "{:.1f}", "%")),
        ("Maximum drawdown", fmt(d.get("mdd"), "{:.1f}", "%")),
        ("Benchmark total return (same window)", fmt(d.get("bench_return"), "{:+.1f}", "%")),
        ("Correlation to benchmark (returns)", fmt(d.get("bench_corr"), "{:.2f}")),
        ("Latest rolling volatility", fmt(d.get("rolling_vol"), "{:.1f}", "%")),
        ("Latest RVOL (date)", f"{fmt(d.get('rvol'))} ({d.get('rvol_date')})" if d.get("rvol") is not None else "unavailable"),
        ("RVOL anomalies, last ~60 sessions", fmt(d.get("rvol_recent_count"), "{:.0f}")),
        ("OBV change, last 20 bars", fmt(d.get("obv_change"), "{:,.0f}")),
        ("CMF (latest)", fmt(d.get("cmf"), "{:+.3f}")),
        ("Latest reported fiscal quarter", fmt(d.get("fin_period"))),
        ("...filed (published)", fmt(d.get("fin_filed"))),
        ("Revenue growth YoY", fmt(d.get("rev_yoy"), "{:+.1f}", "%")),
        ("EPS (diluted, latest quarter)", fmt(d.get("eps"), "{:.2f}")),
        ("Free cash flow (TTM, USD bn)", fmt(d.get("fcf_ttm_bn"), "{:,.1f}")),
        ("Total debt / Debt-to-equity", f"{fmt(d.get('debt_bn'), '{:,.1f}')} bn / {fmt(d.get('de'), '{:.2f}')}"),
        ("P/E (TTM)", fmt(d.get("pe"), "{:.1f}")),
        ("EV/EBITDA (TTM)", fmt(d.get("ev_ebitda"), "{:.1f}")),
        ("FCF yield (TTM)", fmt(d.get("fcf_yield"), "{:.2f}", "%")),
        ("Most recent verified filing", fmt(d.get("last_filing"))),
        ("Most recent unverified headline", fmt(d.get("last_headline"))),
        ("Macro context", d.get("macro_line", "unavailable")),
        ("Data quality status (prices)", d.get("quality", "unavailable")),
    ]
    # optional Market Structure & Forward-Looking Context rows (ms_runner.dashboard_rows); absent -> table unchanged
    rows += [tuple(r) for r in d.get("ms_rows", [])]
    return pd.DataFrame(rows, columns=["Item", "Value"]).set_index("Item")


def dashboard_figure(ticker: str, px: pd.Series, bench: Optional[pd.Series], rvol_df: pd.DataFrame, obv: pd.Series,
                     cmf: pd.Series, roll_vol: pd.Series, drawdown: pd.Series, flag_level: float) -> go.Figure:
    fig = make_subplots(rows=4, cols=2, shared_xaxes=False, vertical_spacing=0.08, horizontal_spacing=0.07,
                        subplot_titles=(f"{ticker} price vs benchmark (rebased to 100)", "Drawdown %", "Rolling annualised volatility %",
                                        "RVOL (flagged bars highlighted)", "On-Balance Volume", "Chaikin Money Flow",
                                        "Price & OBV (rebased)", "Volume"))
    p = px.dropna()
    fig.add_trace(go.Scatter(x=p.index, y=p / p.iloc[0] * 100, name=ticker, line=dict(width=1.4)), 1, 1)
    if bench is not None and bench.notna().any():
        b = bench.dropna()
        b = b[b.index >= p.index[0]]
        fig.add_trace(go.Scatter(x=b.index, y=b / b.iloc[0] * 100, name="benchmark", line=dict(width=1, dash="dot")), 1, 1)
    fig.add_trace(go.Scatter(x=drawdown.index, y=drawdown * 100, fill="tozeroy", name="drawdown", line=dict(width=1)), 1, 2)
    fig.add_trace(go.Scatter(x=roll_vol.index, y=roll_vol * 100, name="rolling vol", line=dict(width=1)), 2, 1)
    r = rvol_df["RVOL"]
    fig.add_trace(go.Scatter(x=r.index, y=r, name="RVOL", line=dict(width=0.8)), 2, 2)
    hi = r[r >= flag_level]
    fig.add_trace(go.Scatter(x=hi.index, y=hi, mode="markers", name=f"RVOL >= {flag_level}", marker=dict(size=5)), 2, 2)
    fig.add_trace(go.Scatter(x=obv.index, y=obv, name="OBV", line=dict(width=1)), 3, 1)
    fig.add_trace(go.Scatter(x=cmf.index, y=cmf, name="CMF", line=dict(width=1)), 3, 2)
    o = obv.dropna()
    fig.add_trace(go.Scatter(x=p.index, y=p / p.iloc[0], name="price (rebased 1)", line=dict(width=1)), 4, 1)
    if len(o) and o.max() != o.min():
        fig.add_trace(go.Scatter(x=o.index, y=(o - o.min()) / (o.max() - o.min()) + 0.5, name="OBV (scaled)", line=dict(width=1, dash="dot")), 4, 1)
    fig.add_trace(go.Bar(x=rvol_df.index, y=rvol_df["Volume"], name="volume", marker_line_width=0), 4, 2)
    fig.add_hline(y=0, row=3, col=2, line_width=0.6)
    fig.update_layout(height=1000, width=1150, showlegend=False, title=f"Research dashboard - {ticker} (descriptive; not a trading signal)",
                      margin=dict(l=40, r=20, t=90, b=30))
    return fig
