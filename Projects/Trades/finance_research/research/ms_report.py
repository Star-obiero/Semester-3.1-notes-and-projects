"""'Market Structure & Forward-Looking Context' report section (Markdown) + conflict detection.

Language rules enforced here (and by tests): descriptive wording only - no buy/sell calls, no 'bullish/bearish', no
predictions, no guarantees. Every statement carries a date or a measured value.
"""
from __future__ import annotations

import html as _html
import re
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from . import structure as S
from .structure import DIRECTION

TITLE = "Market Structure & Forward-Looking Context"
FORBIDDEN = [r"\bbuy\b", r"\bsell\b", r"\bbullish\b", r"\bbearish\b", r"\bwill (rise|fall|rally|drop|break|reach)\b", r"\bguarantee[sd]?\b",
             r"\bprice target\b", r"\bexpected to (rise|fall)\b", r"\bstrong buy\b", r"\bgo long\b", r"\bgo short\b"]


def lint_text(text: str) -> List[str]:
    """Return the forbidden phrases found (empty list = clean)."""
    return [p for p in FORBIDDEN if re.search(p, text, flags=re.I)]


def md_table(df: pd.DataFrame, floatfmt: str = "{:,.2f}", max_rows: Optional[int] = None) -> str:
    if df is None or len(df) == 0:
        return "_(none)_"
    d = df.head(max_rows) if max_rows else df

    def f(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "n/a"
        if isinstance(v, (float, np.floating)):
            return floatfmt.format(v)
        return str(v).replace("|", "/").replace("\n", " ")
    cols = list(d.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, r in d.iterrows():
        lines.append("| " + " | ".join(f(r[c]) for c in cols) + " |")
    return "\n".join(lines)


def md_to_html(md: str) -> str:
    """Tiny converter for exactly the Markdown subset this module emits (headings, bullets, tables, bold, italics, paragraphs)."""
    def inline(t: str) -> str:
        t = _html.escape(t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"(?<![\w*])_(.+?)_(?![\w*])", r"<i>\1</i>", t)
        return re.sub(r"`(.+?)`", r"<code>\1</code>", t)
    out, lines, i = [], md.split("\n"), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|"):
            block = []
            while i < len(lines) and lines[i].startswith("|"):
                block.append(lines[i])
                i += 1
            rows = [[c.strip() for c in b.strip().strip("|").split("|")] for b in block if not re.fullmatch(r"\|[-| ]+\|", b.strip())]
            h = "<table><thead><tr>" + "".join(f"<th>{inline(c)}</th>" for c in rows[0]) + "</tr></thead><tbody>"
            h += "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:]) + "</tbody></table>"
            out.append(h)
            continue
        m = re.match(r"(#{1,4})\s+(.*)", ln)
        if m:
            out.append(f"<h{len(m.group(1))}>{inline(m.group(2))}</h{len(m.group(1))}>")
        elif ln.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{inline(lines[i][2:])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        elif ln.strip():
            out.append(f"<p>{inline(ln)}</p>")
        i += 1
    css = ("body{font-family:Segoe UI,Arial,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#222}"
           "table{border-collapse:collapse;margin:8px 0;font-size:13px}th,td{border:1px solid #ccc;padding:4px 8px;text-align:left}"
           "th{background:#f0f0f0}h1,h2{border-bottom:1px solid #ddd;padding-bottom:4px}")
    return f"<!doctype html><html><head><meta charset='utf-8'><title>{TITLE}</title><style>{css}</style></head><body>{''.join(out)}</body></html>"


# ----------------------------------------------------------------------------------------------- conflicts
def detect_conflicts(structure: Dict[str, dict], relation: dict, ma_interp: dict, ma_table: pd.DataFrame, zones: pd.DataFrame,
                     fresh: dict, events: pd.DataFrame) -> List[dict]:
    """Disagreements between indicators. Each item: {'topic','statement','evidence'}."""
    out: List[dict] = []
    names = list(structure)
    if relation["label"] == "Diverging":
        out.append({"topic": "Short vs longer-term structure", "statement": relation["detail"],
                    "evidence": "; ".join(f"{k}: {structure[k]['classification']} ({structure[k].get('return_pct', float('nan')):+.1f}% over {structure[k]['window']} bars)"
                                           for k in names if "return_pct" in structure[k])})
    elif relation["label"] == "Mixed":
        out.append({"topic": "Windows do not agree", "statement": relation["detail"], "evidence": "classifications: " + ", ".join(f"{k}={v}" for k, v in relation["classifications"].items())})
    for k, r in structure.items():
        for c in r.get("contradictions", []):
            out.append({"topic": f"Swing structure vs statistics ({k} window)", "statement": c, "evidence": f"classification '{r['classification']}', window {r['window']} bars"})
    for c in ma_interp.get("conflicts", []):
        out.append({"topic": "Moving-average structure", "statement": c, "evidence": f"price is above {ma_interp.get('n_above', '?')} of {ma_interp.get('n_valid', '?')} averages"})
    # structure vs. position relative to the longest moving average
    valid = ma_table[ma_table["Latest"].notna()] if len(ma_table) else ma_table
    if len(valid) and names:
        longest = valid.sort_values("Window").iloc[-1]
        d_long = DIRECTION.get(structure[names[-1]]["classification"])
        if d_long == 1 and longest["Price vs average"] == "Below":
            out.append({"topic": "Structure vs long moving average", "statement": f"longer-window swing structure is rising but price is below the {int(longest['Window'])}-bar average",
                        "evidence": f"price {longest['Distance %']:+.1f}% vs SMA{int(longest['Window'])}"})
        if d_long == -1 and longest["Price vs average"] == "Above":
            out.append({"topic": "Structure vs long moving average", "statement": f"longer-window swing structure is falling but price is above the {int(longest['Window'])}-bar average",
                        "evidence": f"price {longest['Distance %']:+.1f}% vs SMA{int(longest['Window'])}"})
        d_short = DIRECTION.get(structure[names[0]]["classification"])
        s_ma = valid.sort_values("Window").iloc[0]
        if d_short == 1 and s_ma["Slope label"] == "Falling" or d_short == -1 and s_ma["Slope label"] == "Rising":
            out.append({"topic": "Short structure vs short moving average", "statement": f"short-window structure and the {int(s_ma['Window'])}-bar average slope point in opposite directions",
                        "evidence": f"{structure[names[0]]['classification']}; SMA{int(s_ma['Window'])} {s_ma['Slope label'].lower()}"})
    if len(zones):
        near = zones[(zones["Distance (ATR)"] <= 1.0)]
        if len(near) >= 2 and set(near["Role vs latest close"]) >= {"Support (below)", "Resistance (above)"}:
            out.append({"topic": "Price is sandwiched between zones", "statement": "price sits within about one ATR of both a support zone and a resistance zone, so nearby levels pull in both directions",
                        "evidence": "; ".join(f"{r['Zone']} {r['Role vs latest close'].split(' ')[0].lower()} {r['Distance (ATR)']:.2f} ATR away" for _, r in near.head(4).iterrows())})
    if fresh.get("price_status") in ("Delayed", "Stale", "Missing", "Unable to verify"):
        out.append({"topic": "Data currency", "statement": f"price data is labelled '{fresh['price_status']}'; every structure statement describes the data as of its last bar, not the present",
                    "evidence": fresh.get("banner", "")})
    for iss in fresh.get("checks", {}).get("issues", []):
        out.append({"topic": "Data reliability", "statement": iss, "evidence": "from the price-data checks in the freshness monitor"})
    if len(events):
        soon = events[(events["Timing"].isin(["Upcoming", "Today"])) & (events["Days until"].fillna(999) <= 10)]
        if len(soon):
            out.append({"topic": "Catalyst inside the next 10 days", "statement": "historical price structure was measured before these events and can change quickly around them",
                        "evidence": "; ".join(f"{r['Event']} on {r['Date']} ({r['Date status'].lower()})" for _, r in soon.head(4).iterrows())})
    return out


# ----------------------------------------------------------------------------------------------- narrative
def _swing_line(r: dict) -> str:
    hs, ls = r.get("swing_highs"), r.get("swing_lows")
    if hs is None or ls is None:
        return ""
    fh = ", ".join(f"{p.date()} {v:.2f}" for p, v in zip(hs["date"], hs["price"])) or "none"
    fl = ", ".join(f"{p.date()} {v:.2f}" for p, v in zip(ls["date"], ls["price"])) or "none"
    return f"swing highs: {fh}; swing lows: {fl}"


def build_report(ticker: str, *, banner: str, structure: Dict[str, dict], relation: dict, changes: pd.DataFrame, zones_all: pd.DataFrame,
                 zones_show: pd.DataFrame, ma_table: pd.DataFrame, ma_order: dict, ma_interp: dict, cross: pd.DataFrame, cross_stats: pd.DataFrame,
                 events: pd.DataFrame, coverage: pd.DataFrame, event_notes: List[str], fresh_table: pd.DataFrame, fresh: dict,
                 conflicts: List[dict], cfg_ms, frequency: str = "1d", reaction: Optional[dict] = None) -> str:
    unit = "sessions" if frequency == "1d" else "bars"
    L: List[str] = [f"# {TITLE}: {ticker}", "", f"> **Data as-of.** {banner}", "",
                    "> This section describes measured historical price behaviour and scheduled events. It is not a forecast, a trading signal or a recommendation."]
    # ---- A
    L += ["", "## A. Current price structure", "", "**What the price action shows (measured history):**", ""]
    rows = []
    for k, r in structure.items():
        ch = changes.loc[k] if k in changes.index else None
        rows.append({"Window": f"{k} ({r['window']} {unit})", "Period": f"{r['start'].date()} to {r['end'].date()}" if "start" in r else "n/a",
                     "Change %": ch["Change %"] if ch is not None else np.nan, "Structure classification": r["classification"],
                     "Where close sits in window range": f"{r['close_position_in_range']:.0%}" if r.get("close_position_in_range") == r.get("close_position_in_range") and "close_position_in_range" in r else "n/a",
                     "Basis": (r["evidence"][0] if r.get("evidence") else r.get("reason", ""))})
    L.append(md_table(pd.DataFrame(rows)))
    L.append("")
    for k, r in structure.items():
        sl = _swing_line(r)
        extra = f" Not classified because: {r['reason']}." if r["classification"] in (S.INSUFFICIENT, S.MIXED) and r.get("reason") else ""
        L.append(f"- **{k}**: {r['classification']}.{extra} {sl}")
    L += ["", f"**Consistency with the longer-term picture:** {relation['label']} - {relation['detail']}.",
          "", "_Method:_ " + S.METHODOLOGY]
    # ---- B
    L += ["", "## B. Support & resistance (historical zones)", ""]
    if len(zones_show):
        z = zones_show.copy()
        z["Zone range"] = z.apply(lambda r: f"{r['Lower']:.2f} - {r['Upper']:.2f}", axis=1)
        z["Distance from latest close"] = z.apply(lambda r: f"{r['Distance to nearest edge']:.2f} ({r['Distance %']:.1f}%, {r['Distance (ATR)']:.1f} ATR)", axis=1)
        z["Observed"] = z.apply(lambda r: f"{r['First observed']} to {r['Last touched']}", axis=1)
        z["Past reactions / close-throughs"] = z.apply(lambda r: f"{int(r['Reactions'])} / {int(r['Close-throughs'])}", axis=1)
        L.append(md_table(z[["Zone", "Role vs latest close", "Zone range", "Touch episodes", "Past reactions / close-throughs", "Observed", "Interaction strength", "Distance from latest close"]]))
        L += ["", f"Latest close {zones_show['Latest close'].iloc[0]:.2f} as of {zones_show['As of'].iloc[0]}. {len(zones_all)} candidate zone(s) were found in the look-back; the nearest ones on each side are shown.",
              "These are areas where price interacted before. Past interaction does not make a level a barrier: price can pass through, stall inside or ignore any zone, and wide zones collect more touches mechanically."]
    else:
        L.append("No support/resistance zone could be derived (insufficient history or too few swings).")
    from .levels import METHODOLOGY as LM
    L += ["", "_Method:_ " + LM]
    # ---- C
    L += ["", "## C. Moving average context", ""]
    t = ma_table.reset_index()[["Average", "Latest", "Price vs average", "Distance %", [c for c in ma_table.columns if c.startswith("Slope %")][0], "Slope label"]]
    L.append(md_table(t))
    L += ["", f"**Reading:** {ma_interp['summary']}", "", f"**Ordering:** {ma_order['state']}."]
    if len(ma_order["pairs"]):
        L += ["", md_table(ma_order["pairs"])]
    if len(cross):
        L += ["", "**Most recent crossover events** (a single crossover is not sufficient evidence of what price does next):", "", md_table(cross.head(6), max_rows=6)]
    if len(cross_stats):
        L += ["", "**How consistent were past established crossovers?** Compare each row with the baseline row (all bars):", "", md_table(cross_stats)]
    from .mastructure import METHODOLOGY as MM
    L += ["", "_Method:_ " + MM]
    # ---- D
    L += ["", "## D. Upcoming catalysts", ""]
    up = events[events["Timing"].isin(["Upcoming", "Today"])] if len(events) else events
    if len(up):
        L.append(md_table(up[["Date", "Time", "Event", "Category", "Date status", "Source", "Source URL"]], max_rows=25))
        L += ["", "Every listed event may increase uncertainty or volatility around its date; none of them implies a direction."]
        if reaction and reaction.get("n"):
            L.append(f"Past earnings reactions: median first-session move {reaction['median_abs_pct']:.1f}% (absolute) over {reaction['n']} releases vs {reaction['typical_daily_abs_pct']:.1f}% on an ordinary day (small sample).")
    else:
        gaps = len(coverage) and coverage["Status"].str.contains("UNAVAILABLE|NOT COLLECTED").any()
        L.append(f"No upcoming events within {cfg_ms.event_horizon_days} days were retrieved."
                 + (" **The calendar is incomplete (see coverage below), so this does NOT mean nothing is scheduled.**" if gaps else ""))
    rec = events[events["Timing"] == "Recent"] if len(events) else events
    if len(rec):
        L += ["", f"**Recent announcements (last {cfg_ms.event_recent_days} days):**", "", md_table(rec[["Date", "Event", "Category", "Date status", "Source"]].tail(8))]
    L += ["", "**Calendar coverage:**", "", md_table(coverage)]
    L += [""] + [f"- {n}" for n in event_notes]
    # ---- E
    L += ["", "## E. Data reliability", "", f"Price data status: **{fresh['price_status']}**. {banner}", "", md_table(fresh_table[["Dataset", "Data source", "Last observation date", "Freshness status", "Validation status"]])]
    for iss in fresh.get("checks", {}).get("issues", []):
        L.append(f"- Flag: {iss}")
    L += ["- All prices are end-of-day or delayed vendor data; nothing in this report is live.",
          "- Limitations: free vendor data can be revised, holidays are not modelled in the lag count, and event calendars are incomplete by construction."]
    # ---- F
    L += ["", "## F. Conflicting evidence", ""]
    if conflicts:
        L += [f"- **{c['topic']}:** {c['statement']} _(evidence: {c['evidence']})_" for c in conflicts]
    else:
        L.append("No disagreement between the indicators was detected by the automated checks. That does not mean the picture is unambiguous - the checks cover only the comparisons listed in the methodology.")
    L += ["", "**What remains uncertain / additional research required:**"]
    todo = ["Verify unusual price moves and the latest bar against a second data source before relying on them."] if fresh.get("checks", {}).get("issues") else []
    todo += ["Confirm upcoming company dates (earnings, calls, investor events) on the company's investor-relations page; third-party dates can be provisional.",
             "Compare this structure with the benchmark and sector (the module looks at this ticker alone).",
             "Read the most recent filings and results for fundamental context - price structure says nothing about why price moved."]
    L += [f"- {t_}" for t_ in todo]
    L += ["", "_Research support only: historical statistics are descriptive, not predictive, and are not investment advice or a trading signal._"]
    return "\n".join(L)
