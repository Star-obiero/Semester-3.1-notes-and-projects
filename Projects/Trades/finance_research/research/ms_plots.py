"""Market-structure charts (Plotly, same conventions as plots.py / dashboard.py: default template, unified legend below).

Every figure carries the data as-of banner so a historical chart is never mistaken for a live one.
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

SUPPORT_FILL, RESIST_FILL, INSIDE_FILL = "rgba(31,119,180,0.16)", "rgba(214,39,40,0.14)", "rgba(127,127,127,0.20)"
MA_COLORS = {20: "#ff7f0e", 50: "#2ca02c", 100: "#9467bd", 200: "#8c564b"}
SCOPE_COLORS = {"Company": "#1f77b4", "Economic": "#ff7f0e"}
STATUS_SYMBOL = {"Confirmed": "circle", "Estimated": "circle-open", "Unverified": "x"}
STRENGTH_SHORT = {"Stronger historical interaction": "stronger", "Moderate historical interaction": "moderate", "Weaker / isolated interaction": "weaker"}


def _banner_text(banner: str, width: int = 150) -> str:
    out, line = [], ""
    for w in banner.split():
        if len(line) + len(w) + 1 > width:
            out.append(line)
            line = w
        else:
            line = f"{line} {w}".strip()
    out.append(line)
    return "<br>".join(out)


def _window_buttons(df: pd.DataFrame, windows: Sequence[int], cols=("Low", "High"), extra: Optional[pd.DataFrame] = None, yaxis="yaxis") -> List[dict]:
    """Buttons that re-zoom BOTH axes to the last N bars (Plotly does not auto-scale y when only x is changed)."""
    btns = []
    for n in windows:
        w = df.iloc[-n:] if n < len(df) else df
        lo, hi = float(w[cols[0]].min()), float(w[cols[1]].max())
        if extra is not None:
            e = extra.reindex(w.index)
            lo, hi = min(lo, float(np.nanmin(e.to_numpy()))) if e.notna().any().any() else lo, max(hi, float(np.nanmax(e.to_numpy()))) if e.notna().any().any() else hi
        pad = (hi - lo) * 0.06 or 1.0
        x1 = w.index[-1] + pd.Timedelta(days=max(3, int(len(w) * 0.12)))
        btns.append(dict(label=f"Last {n}" if n < len(df) else "All shown", method="relayout",
                         args=[{"xaxis.range": [str(w.index[0].date()), str(x1.date())], f"{yaxis}.range": [lo - pad, hi + pad]}]))
    return btns


def price_structure_figure(ticker: str, df: pd.DataFrame, swings: pd.DataFrame, zones: pd.DataFrame, ma: pd.DataFrame, banner: str,
                           lookback: int = 500, windows: Sequence[int] = (60, 120, 250, 500)) -> go.Figure:
    d = df.dropna(subset=["Open", "High", "Low", "Close"]).iloc[-lookback:]
    fig = go.Figure()
    if d.empty:
        fig.add_annotation(text="Price data unavailable - no chart", showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper")
        return fig
    fig.add_trace(go.Candlestick(x=d.index, open=d["Open"], high=d["High"], low=d["Low"], close=d["Close"], name="OHLC",
                                 increasing_line_width=1, decreasing_line_width=1))
    for c in ma.columns:
        w = int(c.replace("SMA", ""))
        s = ma[c].reindex(d.index)
        if s.notna().any():
            fig.add_trace(go.Scatter(x=s.index, y=s, name=f"{w}-bar SMA", mode="lines", line=dict(width=1.3, color=MA_COLORS.get(w))))
    if len(swings):
        sw = swings[swings["date"] >= d.index[0]]
        for typ, sym, name, pos in (("high", "triangle-down", "Swing high (confirmed)", "top center"), ("low", "triangle-up", "Swing low (confirmed)", "bottom center")):
            s = sw[sw["type"] == typ]
            fig.add_trace(go.Scatter(x=s["date"], y=s["price"], mode="markers", name=name, marker=dict(symbol=sym, size=9, color="black", line=dict(width=0.5, color="white")),
                                     customdata=np.stack([s["confirmed_on"].dt.strftime("%Y-%m-%d")], axis=-1) if len(s) else None,
                                     hovertemplate="%{x|%Y-%m-%d}<br>price %{y:.2f}<br>knowable from %{customdata[0]}<extra>" + name + "</extra>"))
    x0, x1 = d.index[0], d.index[-1] + pd.Timedelta(days=int(len(d) * 0.12))
    if len(zones):
        for _, z in zones.iterrows():
            role = z["Role vs latest close"]
            fill = INSIDE_FILL if role.startswith("Price inside") else RESIST_FILL if role.startswith("Resistance") else SUPPORT_FILL
            fig.add_shape(type="rect", xref="x", yref="y", x0=x0, x1=x1, y0=z["Lower"], y1=z["Upper"], fillcolor=fill, line=dict(width=0), layer="below")
            short = "R" if role.startswith("Resistance") else "S" if role.startswith("Support") else "in"
            fig.add_annotation(x=x1, y=z["Midpoint"], xref="x", yref="y", xanchor="right", showarrow=False, font=dict(size=9),
                               text=f"{z['Zone']} {short} {z['Lower']:.1f}-{z['Upper']:.1f} ({STRENGTH_SHORT.get(z['Interaction strength'], '')}, {int(z['Touch episodes'])} touches)")
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker=dict(size=10, symbol="square", color=SUPPORT_FILL.replace("0.16", "0.6")), name="Historical support zone"))
        fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", marker=dict(size=10, symbol="square", color=RESIST_FILL.replace("0.14", "0.6")), name="Historical resistance zone"))
    last = d["Close"].iloc[-1]
    fig.add_trace(go.Scatter(x=[d.index[-1]], y=[last], mode="markers+text", name="Latest close", text=[f"{last:.2f}"], textposition="middle right",
                             marker=dict(size=8, color="black")))
    n0 = min(250, len(d))
    lo, hi = float(d["Low"].iloc[-n0:].min()), float(d["High"].iloc[-n0:].max())
    fig.update_layout(
        title=dict(text=f"{ticker} - price structure, swings, historical support/resistance zones and moving averages (descriptive; not a forecast)", font=dict(size=14)),
        xaxis=dict(title="Date (trading days; weekends removed)", rangeslider=dict(visible=False), rangebreaks=[dict(bounds=["sat", "mon"])]),
        yaxis=dict(title="Price (USD)"), height=760, hovermode="closest", legend=dict(orientation="h", y=-0.14),
        margin=dict(t=110, b=150),
        annotations=list(fig.layout.annotations) + [dict(text=_banner_text(banner), xref="paper", yref="paper", x=0, y=-0.30, showarrow=False, align="left", font=dict(size=10, color="#a00"))],
        updatemenus=[dict(type="buttons", direction="right", x=0.0, y=1.09, xanchor="left", buttons=_window_buttons(d, [n for n in windows if n <= len(d)] + ([len(d)] if len(d) not in windows else []),
                                                                                                                      extra=ma.reindex(d.index)))])
    fig.update_xaxes(range=[str(d.index[-min(250, len(d))].date()), str(x1.date())])
    pad = (hi - lo) * 0.06
    fig.update_yaxes(range=[lo - pad, hi + pad])
    return fig


def trend_figure(ticker: str, close: pd.Series, ma: pd.DataFrame, cross: pd.DataFrame, windows: Dict[str, int], banner: str,
                 chart_pairs: Sequence[str] = ("SMA50/SMA200", "SMA20/SMA50"), lookback: int = 750,
                 buttons: Sequence[int] = (120, 250, 500, 750)) -> go.Figure:
    c = close.dropna().iloc[-lookback:]
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.72, 0.28], vertical_spacing=0.05,
                        subplot_titles=(f"{ticker} close, moving averages, fitted short/medium/long trends and established crossovers",
                                        "Moving-average spread (% of slower average): above 0 = faster average above slower"))
    if c.empty:
        fig.add_annotation(text="Price data unavailable - no chart", showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper")
        return fig
    fig.add_trace(go.Scatter(x=c.index, y=c, name="Close", mode="lines", line=dict(width=1.4, color="#333")), 1, 1)
    for col in ma.columns:
        w = int(col.replace("SMA", ""))
        s = ma[col].reindex(c.index)
        if s.notna().any():
            fig.add_trace(go.Scatter(x=s.index, y=s, name=f"{w}-bar SMA", mode="lines", line=dict(width=1.1, color=MA_COLORS.get(w))), 1, 1)
    palette = {"short": "#d62728", "medium": "#1f77b4", "long": "#7f7f7f"}
    for name, n in windows.items():
        w = c.iloc[-n:]
        if len(w) >= max(5, n // 2):
            y = np.log(w.to_numpy())
            x = np.arange(len(y))
            k, b = np.polyfit(x, y, 1)
            fit = np.exp(k * x + b)
            fig.add_trace(go.Scatter(x=w.index, y=fit, mode="lines", name=f"{name} trend fit ({n} bars, {(np.exp(k) - 1) * 100:+.2f}%/bar)",
                                     line=dict(width=2.5, dash="dash", color=palette.get(name, "#000"))), 1, 1)
    if len(cross):
        cc = cross[(cross["Status"] == "Established") & cross["Pair"].isin(chart_pairs)].copy()
        cc["Date"] = pd.to_datetime(cc["Date"])
        cc = cc[cc["Date"] >= c.index[0]]
        for pair, g in cc.groupby("Pair"):
            for up, sym, nm in ((True, "triangle-up", "fast above slow"), (False, "triangle-down", "fast below slow")):
                gg = g[g["Event"].str.contains("above") == up]
                if len(gg):
                    fig.add_trace(go.Scatter(x=gg["Date"], y=gg["Close"], mode="markers", name=f"{pair} cross: {nm}",
                                             marker=dict(symbol=sym, size=11 if pair == "SMA50/SMA200" else 8, line=dict(width=1, color="black"),
                                                         color="#2ca02c" if up else "#d62728"),
                                             text=gg["Event"] + " " + gg["Conventional label"], hovertemplate="%{x|%Y-%m-%d}<br>%{text}<br>close %{y:.2f}<extra></extra>"), 1, 1)
    spreads = {}
    for pair in ("SMA20/SMA50", "SMA50/SMA200"):
        f, s = (int(p.replace("SMA", "")) for p in pair.split("/"))
        if f"SMA{f}" in ma and f"SMA{s}" in ma:
            sp = ((ma[f"SMA{f}"] / ma[f"SMA{s}"] - 1) * 100).reindex(c.index)
            spreads[pair] = sp
            fig.add_trace(go.Scatter(x=sp.index, y=sp, name=f"{pair} spread %", mode="lines", line=dict(width=1.2)), 2, 1)
    fig.add_hline(y=0, row=2, col=1, line_width=0.8, line_dash="dash", line_color="grey")
    sp_df = pd.DataFrame(spreads)
    btns = []
    for n in [b for b in buttons if b <= len(c)] + ([len(c)] if len(c) not in buttons else []):
        w = c.iloc[-n:]
        lo, hi = float(w.min()), float(w.max())
        e = ma.reindex(w.index)
        if e.notna().any().any():
            lo, hi = min(lo, float(np.nanmin(e.to_numpy()))), max(hi, float(np.nanmax(e.to_numpy())))
        pad = (hi - lo) * 0.06 or 1
        rng = {"xaxis.range": [str(w.index[0].date()), str((w.index[-1] + pd.Timedelta(days=3)).date())], "yaxis.range": [lo - pad, hi + pad]}
        if len(sp_df):
            s2 = sp_df.reindex(w.index)
            if s2.notna().any().any():
                a, b = float(np.nanmin(s2.to_numpy())), float(np.nanmax(s2.to_numpy()))
                rng["yaxis2.range"] = [a - (b - a) * 0.06, b + (b - a) * 0.06]
        btns.append(dict(label=f"Last {n}" if n < len(c) else "All shown", method="relayout", args=[rng]))
    fig.update_layout(height=780, hovermode="x unified", legend=dict(orientation="h", y=-0.16), margin=dict(t=120, b=150),
                      title=dict(text=f"{ticker} - trend and moving-average structure (descriptive; fitted lines summarise the past, they do not project it)", font=dict(size=14)),
                      annotations=list(fig.layout.annotations) + [dict(text=_banner_text(banner), xref="paper", yref="paper", x=0, y=-0.32, showarrow=False, align="left", font=dict(size=10, color="#a00"))],
                      updatemenus=[dict(type="buttons", direction="right", x=0, y=1.13, xanchor="left", buttons=btns)])
    fig.update_yaxes(title_text="Price (USD)", row=1, col=1)
    fig.update_yaxes(title_text="Spread (%)", row=2, col=1)
    fig.update_xaxes(title_text="Date", row=2, col=1, rangebreaks=[dict(bounds=["sat", "mon"])])
    return fig


def event_timeline_figure(ticker: str, events: pd.DataFrame, as_of: Optional[pd.Timestamp], banner: str, horizon_days: int = 60, recent_days: int = 45,
                          coverage_note: str = "") -> go.Figure:
    fig = go.Figure()
    ev = events[events["Timing"].isin(["Upcoming", "Today", "Recent"])] if len(events) else events
    ref = pd.Timestamp(as_of).normalize() if as_of is not None else pd.Timestamp.now().normalize()
    if ev is None or len(ev) == 0:
        fig.add_annotation(text="No events retrieved - the event calendar is unavailable or incomplete.<br>"
                                "Absence from this chart does NOT mean nothing is scheduled (see the coverage table).",
                           showarrow=False, x=0.5, y=0.5, xref="paper", yref="paper", font=dict(size=14))
        fig.update_xaxes(visible=False)
        fig.update_yaxes(visible=False)
    else:
        order = [c for c in reversed(sorted(ev["Category"].unique()))]
        for scope in ("Company", "Economic"):
            for status in ("Confirmed", "Estimated", "Unverified"):
                g = ev[(ev["Scope"] == scope) & (ev["Date status"] == status)]
                if g.empty:
                    continue
                fig.add_trace(go.Scatter(
                    x=pd.to_datetime(g["Date"]), y=g["Category"], mode="markers+text", name=f"{scope} - {status.lower()} date",
                    text=[(e[:34] + "...") if len(e) > 36 else e for e in g["Event"]], textposition="top center", textfont=dict(size=9),
                    marker=dict(symbol=STATUS_SYMBOL[status], size=13, color=SCOPE_COLORS[scope], line=dict(width=2, color=SCOPE_COLORS[scope])),
                    customdata=np.stack([g["Event"], g["Date status"], g["Time"], g["Source"], g["Source URL"], g["Retrieved UTC"], g["Volatility note"]], axis=-1),
                    hovertemplate=("<b>%{customdata[0]}</b><br>%{x|%a %Y-%m-%d} %{customdata[2]}<br>date status: %{customdata[1]}<br>source: %{customdata[3]}"
                                   "<br>%{customdata[4]}<br>retrieved %{customdata[5]}<br>%{customdata[6]}<extra></extra>")))
        fig.update_yaxes(categoryorder="array", categoryarray=order, title="Event category")
    x0, x1 = ref - pd.Timedelta(days=recent_days), ref + pd.Timedelta(days=horizon_days)
    fig.add_shape(type="line", x0=ref, x1=ref, y0=0, y1=1, xref="x", yref="paper", line=dict(width=1.5, dash="dash", color="black"))
    fig.add_annotation(x=ref, y=1.0, xref="x", yref="paper", text=f"data as of {ref.date()}", showarrow=False, yanchor="bottom", font=dict(size=10))
    sub = "Filled marker = confirmed date | open marker = estimated | x = unverified. Left of the dashed line = already happened."
    fig.update_layout(title=dict(text=f"{ticker} - event timeline: company and economic events ({sub})", font=dict(size=13)),
                      xaxis=dict(title="Date", range=[x0, x1]), height=520, legend=dict(orientation="h", y=-0.2), margin=dict(t=90, b=130),
                      annotations=list(fig.layout.annotations) + [dict(text=_banner_text(banner + (" " + coverage_note if coverage_note else "")), xref="paper", yref="paper",
                                                                      x=0, y=-0.42, showarrow=False, align="left", font=dict(size=10, color="#a00"))])
    return fig
