"""Plot helpers (Plotly for interactive charts, Matplotlib for static ones)."""
from __future__ import annotations

from typing import Iterable, Optional

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


def plotly_lines(df: pd.DataFrame, title: str, ytitle: str, height: int = 450, dash_cols: Iterable[str] = (),
                 hline: Optional[float] = None, log_y: bool = False) -> go.Figure:
    fig = go.Figure()
    for c in df.columns:
        fig.add_scatter(x=df.index, y=df[c], name=str(c), mode="lines",
                        line=dict(width=1.2, dash="dot" if c in dash_cols else "solid"), connectgaps=False)
    if hline is not None:
        fig.add_hline(y=hline, line_width=0.8, line_dash="dash", line_color="grey")
    fig.update_layout(title=title, xaxis_title="Date", yaxis_title=ytitle, height=height, hovermode="x unified",
                      yaxis_type="log" if log_y else "linear", legend=dict(orientation="h", y=-0.2), margin=dict(t=60, b=40))
    return fig


def mpl_lines(df: pd.DataFrame, title: str, ylabel: str, figsize=(13, 5), hline: Optional[float] = None, legend_cols: int = 1):
    fig, ax = plt.subplots(figsize=figsize)
    for c in df.columns:
        ax.plot(df.index, df[c], lw=1, label=str(c))
    if hline is not None:
        ax.axhline(hline, color="grey", lw=0.8, ls="--")
    ax.set_title(title)
    ax.set_xlabel("Date")
    ax.set_ylabel(ylabel)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator())
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(ax.xaxis.get_major_locator()))
    ax.grid(alpha=0.3)
    ax.legend(loc="upper left", ncol=legend_cols, fontsize=8, frameon=False)
    fig.tight_layout()
    return fig, ax


def candlestick_volume(df: pd.DataFrame, title: str, ma: Optional[pd.DataFrame] = None) -> go.Figure:
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.75, 0.25], vertical_spacing=0.03)
    fig.add_trace(go.Candlestick(x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"], name="OHLC"), 1, 1)
    if ma is not None:
        for c in ma.columns:
            fig.add_trace(go.Scatter(x=ma.index, y=ma[c], name=c, line=dict(width=1)), 1, 1)
    fig.add_trace(go.Bar(x=df.index, y=df["Volume"], name="Volume", marker_line_width=0), 2, 1)
    fig.update_layout(title=title, height=650, xaxis_rangeslider_visible=False, hovermode="x unified",
                      legend=dict(orientation="h", y=-0.1), margin=dict(t=60, b=30))
    fig.update_yaxes(title_text="Price (USD)", row=1, col=1)
    fig.update_yaxes(title_text="Volume (shares)", row=2, col=1)
    fig.update_xaxes(title_text="Date", row=2, col=1)
    return fig


def dual_axis(x_price: pd.Series, price_name: str, y2: pd.Series, y2_name: str, title: str) -> go.Figure:
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Scatter(x=x_price.index, y=x_price, name=price_name, line=dict(width=1.2)), secondary_y=False)
    fig.add_trace(go.Scatter(x=y2.index, y=y2, name=y2_name, line=dict(width=1.2, dash="dot")), secondary_y=True)
    fig.update_layout(title=title, height=430, hovermode="x unified", legend=dict(orientation="h", y=-0.2), margin=dict(t=60, b=40))
    fig.update_xaxes(title_text="Date")
    fig.update_yaxes(title_text=price_name, secondary_y=False)
    fig.update_yaxes(title_text=y2_name, secondary_y=True)
    return fig
