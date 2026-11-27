"""Orchestrates the Market Structure & Forward-Looking Context analysis.

``run_market_structure`` reuses data the pipeline already holds (price frame, yfinance earnings table, SEC filings, headlines)
and performs NO price download. The only new network traffic is the economic calendar (FRED release dates, FOMC page),
cached through ``DataStore`` and degrading to an explicit "unavailable" when it fails.

Also usable stand-alone:  python -m research.ms_runner NVDA   (uses cached prices, fetches missing ones)
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from . import eventcal as EC, levels as LV, mastructure as MA, ms_plots as MP, ms_report as MR, msfreshness as MF, structure as ST
from .config import ResearchConfig
from .freshness import FreshnessMonitor
from .quality import analysis_frame
from .storage import DataStore


@dataclass
class MarketStructureResult:
    ticker: str
    ok: bool
    reason: str = ""
    banner: str = ""
    frame: Optional[pd.DataFrame] = None
    structure: Dict[str, dict] = field(default_factory=dict)
    relation: dict = field(default_factory=dict)
    changes: pd.DataFrame = field(default_factory=pd.DataFrame)
    swings: pd.DataFrame = field(default_factory=pd.DataFrame)
    zones: pd.DataFrame = field(default_factory=pd.DataFrame)
    zones_shown: pd.DataFrame = field(default_factory=pd.DataFrame)
    ma: pd.DataFrame = field(default_factory=pd.DataFrame)
    ma_table: pd.DataFrame = field(default_factory=pd.DataFrame)
    ma_order: dict = field(default_factory=dict)
    ma_interp: dict = field(default_factory=dict)
    crossovers: pd.DataFrame = field(default_factory=pd.DataFrame)
    cross_stats: pd.DataFrame = field(default_factory=pd.DataFrame)
    events: pd.DataFrame = field(default_factory=pd.DataFrame)
    coverage: pd.DataFrame = field(default_factory=pd.DataFrame)
    event_notes: List[str] = field(default_factory=list)
    freshness: pd.DataFrame = field(default_factory=pd.DataFrame)
    fresh: dict = field(default_factory=dict)
    conflicts: List[dict] = field(default_factory=list)
    report_md: str = ""
    figures: Dict[str, object] = field(default_factory=dict)
    summary: Dict[str, str] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)


def run_market_structure(ticker: str, price_df: pd.DataFrame, cfg: ResearchConfig, store: DataStore, monitor: FreshnessMonitor, *,
                         extras: Optional[dict] = None, sec_events: Optional[pd.DataFrame] = None, news: Optional[pd.DataFrame] = None,
                         manual_calendar_path: Optional[str] = None, now: Optional[pd.Timestamp] = None,
                         fred_fetcher: Callable = EC.fetch_fred_release_dates, fomc_fetcher: Callable = EC.fetch_fomc_calendar,
                         make_figures: bool = True, calendar: Optional[dict] = None) -> MarketStructureResult:
    """Never raises for data problems: returns ok=False with a reason, or a result whose failed parts are empty and listed in .errors."""
    now = now or pd.Timestamp.now(tz="UTC")
    now = now if now.tzinfo else now.tz_localize("UTC")
    m = cfg.ms
    res = MarketStructureResult(ticker=ticker, ok=False)
    if price_df is None or len(price_df) == 0 or "Close" not in price_df:
        res.reason = "no price data for this ticker - market-structure analysis skipped"
        res.banner = MF.as_of_banner(ticker, None, None, "n/a", "Missing", -1)
        return res
    df = analysis_frame(price_df)
    res.frame = df
    need = max(m.windows.values()) + max(m.swing_orders.values())
    if df["Close"].notna().sum() < need:
        res.reason = f"only {int(df['Close'].notna().sum())} valid bars; at least {need} are needed"

    def guard(label, fn, default):
        try:
            return fn()
        except Exception as e:                               # a failing component must not take the pipeline down
            res.errors.append(f"{label}: {type(e).__name__}: {str(e)[:200]}")
            return default

    # ---- events first (so their feeds exist for the freshness table); price download is NOT repeated
    ex = extras or {}
    cal = calendar if calendar is not None else guard("event calendar", lambda: EC.get_event_calendar(
        ticker, cfg, store, monitor, earnings=ex.get("earnings_dates"), sec_events=sec_events, news=news, close=df["Close"],
        manual_path=manual_calendar_path, now=now, fred_fetcher=fred_fetcher, fomc_fetcher=fomc_fetcher),
        {"events": pd.DataFrame(columns=EC.EVENT_COLUMNS), "coverage": pd.DataFrame(columns=["Component", "Source", "Status"]),
         "notes": ["Event calendar failed to build - treat the calendar as unavailable."], "reaction": {"n": 0}, "rejected": []})
    res.events, res.coverage, res.event_notes = cal["events"], cal["coverage"], cal["notes"]

    # ---- freshness
    fr = MF.build_table(ticker, price_df, monitor, cfg, now=now)
    MF.register(monitor, fr["table"])
    res.freshness, res.fresh, res.banner = fr["table"], fr, fr["banner"]

    # ---- structure
    res.structure = guard("price structure", lambda: ST.multi_window_structure(
        df, m.windows, m.swing_orders, min_move_atr=m.swing_min_move_atr, compare_tol_atr=m.swing_compare_tol_atr, atr_n=m.atr_window,
        min_coverage=m.min_window_coverage), {})
    res.relation = ST.relate_windows(res.structure) if res.structure else {"label": "Insufficient evidence", "detail": "structure unavailable", "classifications": {}}
    res.changes = guard("window changes", lambda: ST.window_changes(df, m.windows), pd.DataFrame())
    res.swings = guard("swings", lambda: ST.find_swings(df.iloc[-(m.sr_lookback + 50):], m.sr_order, m.swing_min_move_atr, m.atr_window), pd.DataFrame())

    # ---- support / resistance
    res.zones = guard("support/resistance", lambda: LV.support_resistance_zones(
        df, lookback=m.sr_lookback, order=m.sr_order, min_move_atr=m.swing_min_move_atr, atr_n=m.atr_window, tol_atr=m.sr_tol_atr,
        max_width_atr=m.sr_max_width_atr, pad_atr=m.sr_pad_atr, touch_gap=m.sr_touch_gap, reaction_atr=m.sr_reaction_atr,
        reaction_bars=m.sr_reaction_bars, break_atr=m.sr_break_atr, strong=m.sr_strong, moderate=m.sr_moderate), pd.DataFrame())
    res.zones_shown = LV.select_for_display(res.zones, m.sr_max_per_side) if len(res.zones) else res.zones

    # ---- moving averages
    close = df["Close"].dropna()
    res.ma = MA.sma_frame(close, m.ma_windows)
    res.ma_table = guard("MA table", lambda: MA.ma_table(close, m.ma_windows, m.ma_slope_lookback, m.ma_flat_sigma), pd.DataFrame())
    res.ma_order = guard("MA ordering", lambda: MA.ordering(close, m.ma_windows), {"pairs": pd.DataFrame(), "state": "unavailable", "available": []})
    res.crossovers = guard("crossovers", lambda: MA.all_crossovers(close, m.cross_pairs, m.cross_min_hold), pd.DataFrame())
    res.cross_stats = guard("crossover stats", lambda: MA.crossover_reliability(res.crossovers, close), pd.DataFrame())
    res.ma_interp = guard("MA interpretation", lambda: MA.interpret(res.ma_table, res.ma_order, res.crossovers, close.index[-1], m.ma_slope_lookback),
                          {"summary": "unavailable", "notes": [], "conflicts": []})

    # ---- conflicts + report
    res.conflicts = guard("conflict detection", lambda: MR.detect_conflicts(res.structure, res.relation, res.ma_interp, res.ma_table, res.zones_shown, fr, res.events), [])
    res.report_md = guard("report", lambda: MR.build_report(
        ticker, banner=res.banner, structure=res.structure, relation=res.relation, changes=res.changes, zones_all=res.zones, zones_show=res.zones_shown,
        ma_table=res.ma_table, ma_order=res.ma_order, ma_interp=res.ma_interp, cross=res.crossovers, cross_stats=res.cross_stats, events=res.events,
        coverage=res.coverage, event_notes=res.event_notes, fresh_table=res.freshness, fresh=fr, conflicts=res.conflicts, cfg_ms=m,
        frequency=cfg.frequency, reaction=cal.get("reaction")), f"# {MR.TITLE}\n\nreport generation failed: see errors")
    res.summary = summarize(res, cfg)

    # ---- figures
    if make_figures:
        res.figures["price_structure"] = guard("price chart", lambda: MP.price_structure_figure(ticker, df, res.swings, res.zones_shown, res.ma, res.banner), None)
        res.figures["trend"] = guard("trend chart", lambda: MP.trend_figure(ticker, close, res.ma, res.crossovers, m.windows, res.banner), None)
        res.figures["events"] = guard("event chart", lambda: MP.event_timeline_figure(
            ticker, res.events, close.index[-1], res.banner, m.event_horizon_days, m.event_recent_days,
            "Event calendar is incomplete - see coverage table." if len(res.coverage) and res.coverage["Status"].str.contains("UNAVAILABLE|NOT COLLECTED").any() else ""), None)
    res.ok = bool(res.structure) or bool(len(res.zones)) or bool(len(res.ma_table))
    return res


# --------------------------------------------------------------------------------------------- summaries
def summarize(res: MarketStructureResult, cfg: ResearchConfig) -> Dict[str, str]:
    s: Dict[str, str] = {"as_of": res.banner}
    if res.structure:
        s["structure"] = "; ".join(f"{k}: {v['classification']}" for k, v in res.structure.items())
        s["structure_vs_long"] = f"{res.relation['label']} - {res.relation['detail']}"
    if len(res.zones_shown):
        z = res.zones_shown
        for role, key in (("Support (below)", "support"), ("Resistance (above)", "resistance")):
            g = z[z["Role vs latest close"] == role]
            if len(g):
                r = g.sort_values("Distance to nearest edge").iloc[0]
                s[f"nearest_{key}"] = (f"{r['Zone']} {r['Lower']:.2f}-{r['Upper']:.2f} ({r['Distance %']:.1f}% away; {r['Touch episodes']} touches; "
                                       f"{r['Interaction strength'].lower()})")
        inside = z[z["Role vs latest close"] == "Price inside zone"]
        if len(inside):
            r = inside.iloc[0]
            s["inside_zone"] = f"{r['Zone']} {r['Lower']:.2f}-{r['Upper']:.2f}"
    if res.ma_interp.get("n_valid"):
        s["ma"] = f"close above {res.ma_interp['n_above']} of {res.ma_interp['n_valid']} averages; ordering: {res.ma_order.get('state', 'n/a')}"
    up = res.events[res.events["Timing"].isin(["Upcoming", "Today"])] if len(res.events) else res.events
    if len(up):
        r = up.sort_values("Date").iloc[0]
        s["next_event"] = f"{r['Date']} {r['Event']} [{r['Date status']}]"
        s["events_upcoming"] = str(len(up))
    else:
        s["next_event"] = "none retrieved (calendar incomplete or unavailable)" if len(res.coverage) and res.coverage["Status"].str.contains("UNAVAILABLE|NOT COLLECTED").any() else "none in horizon"
        s["events_upcoming"] = "0"
    s["calendar_coverage"] = res.event_notes[0] if res.event_notes else "unknown"
    s["freshness"] = res.fresh.get("price_status", "unknown")
    s["conflict_count"] = str(len(res.conflicts))
    return s


def dashboard_rows(res: MarketStructureResult) -> List[tuple]:
    """(Item, Value) rows appended to the existing dashboard summary table."""
    if res is None or not res.summary:
        return [("Market structure", "unavailable")]
    g = res.summary.get
    return [("-- Market structure & forward-looking context --", "(descriptive; not a forecast)"),
            ("Market-structure data as of", g("as_of", "unavailable")),
            ("Price structure (short / medium / long)", g("structure", "unavailable")),
            ("Recent vs longer-term structure", g("structure_vs_long", "unavailable")),
            ("Nearest historical support zone", g("nearest_support", "none identified") + (f"; price inside {g('inside_zone')}" if g("inside_zone") else "")),
            ("Nearest historical resistance zone", g("nearest_resistance", "none identified")),
            ("Moving-average context", g("ma", "unavailable")),
            ("Next catalyst (date status shown)", g("next_event", "unavailable")),
            ("Event-calendar completeness", g("calendar_coverage", "unavailable")),
            ("Market-structure data freshness", g("freshness", "unavailable")),
            ("Conflicting-evidence items", g("conflict_count", "unavailable"))]


def journal_fields(res: MarketStructureResult) -> Dict[str, str]:
    """Auto-filled text for the append-only research journal (journal.new_entry kwargs)."""
    if res is None or not res.summary:
        return {}
    g = res.summary.get
    return {"quantitative_findings_ms": f"Structure ({g('structure', 'n/a')}); {g('structure_vs_long', '')}. MA: {g('ma', 'n/a')}. "
                                        f"Support: {g('nearest_support', 'n/a')}. Resistance: {g('nearest_resistance', 'n/a')}. Data: {g('freshness', 'n/a')}.",
            "news_events_ms": f"Next catalyst: {g('next_event', 'n/a')} ({g('events_upcoming', '0')} upcoming in horizon). {g('calendar_coverage', '')}",
            "contradictory_evidence_ms": " | ".join(f"{c['topic']}: {c['statement']}" for c in res.conflicts) or "no automated conflicts detected",
            "unresolved_questions_ms": "Verify unusual price moves/latest bar on a second source; confirm event dates on primary sources; check benchmark/sector context."}


def save_outputs(res: MarketStructureResult, out_dir: Path, stamp: str, include_plotlyjs: str = "cdn") -> List[Path]:
    """Timestamped, never-overwriting exports: report (md+html), tables (csv) and the three charts (html)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    t = res.ticker
    paths: List[Path] = []

    def w(name: str, writer):
        p = out_dir / name
        if p.exists():
            return
        writer(p)
        paths.append(p)
    w(f"market_structure_{t}_{stamp}.md", lambda p: p.write_text(res.report_md, encoding="utf-8"))
    w(f"market_structure_{t}_{stamp}.html", lambda p: p.write_text(MR.md_to_html(res.report_md), encoding="utf-8"))
    for nm, df in (("zones", res.zones), ("ma_table", res.ma_table.reset_index() if len(res.ma_table) else res.ma_table), ("crossovers", res.crossovers),
                   ("events", res.events), ("event_coverage", res.coverage), ("ms_freshness", res.freshness), ("swings", res.swings)):
        if df is not None and len(df):
            w(f"market_structure_{t}_{nm}_{stamp}.csv", lambda p, df=df: df.to_csv(p, index=False))
    w(f"market_structure_{t}_conflicts_{stamp}.json", lambda p: p.write_text(json.dumps(res.conflicts, indent=2, default=str), encoding="utf-8"))
    first = True
    for nm, fig in res.figures.items():
        if fig is not None:
            w(f"market_structure_{t}_{nm}_{stamp}.html", lambda p, fig=fig: fig.write_html(str(p), include_plotlyjs=include_plotlyjs))
    return paths


def report_sections(res: MarketStructureResult) -> Dict[str, str]:
    """Split the report into its lettered parts: {'head','A',...,'F'} (for notebook cells that interleave charts)."""
    import re
    parts = re.split(r"\n(?=## [A-F]\. )", res.report_md or "")
    out = {"head": parts[0]}
    for p in parts[1:]:
        out[p[3]] = p
    return out


# --------------------------------------------------------------------------------------------- CLI
def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    from .prices import get_prices
    ap = argparse.ArgumentParser(description="Market Structure & Forward-Looking Context for one ticker (research support only).")
    ap.add_argument("ticker")
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--manual-calendar", default="config/event_calendar.csv")
    ap.add_argument("--refresh", action="store_true", help="ignore cache age (raw snapshots are still never overwritten)")
    ap.add_argument("--no-extras", action="store_true", help="skip the third-party earnings-calendar/headline lookups (yfinance)")
    ap.add_argument("--out", default=None, help="output folder (default: <data-dir>/reports)")
    a = ap.parse_args(argv)
    cfg = ResearchConfig(tickers=[a.ticker], selected_ticker=a.ticker, benchmark="", data_dir=a.data_dir, force_refresh=a.refresh).load_secrets()
    cfg.validate()
    store, monitor = DataStore(cfg), FreshnessMonitor(cfg.stale_after_business_days)
    px, info = get_prices(a.ticker, cfg, store, monitor)
    extras, news, sec = {}, None, None
    if not a.no_extras:
        from . import extras as X, events as E
        extras = X.get_extras(a.ticker, cfg, store, monitor)
        news = E.get_news(a.ticker, cfg, store, monitor)
    res = run_market_structure(a.ticker, px, cfg, store, monitor, extras=extras, sec_events=sec, news=news,
                               manual_calendar_path=a.manual_calendar, make_figures=True)
    print(res.report_md if res.report_md else res.reason)
    if res.errors:
        print("\nCOMPONENT ERRORS:", *res.errors, sep="\n- ")
    paths = save_outputs(res, Path(a.out) if a.out else cfg.path("reports"), pd.Timestamp.now(tz="UTC").strftime("%Y%m%dT%H%M%SZ"))
    print("\nSaved:", *[str(p) for p in paths], sep="\n- ")
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
