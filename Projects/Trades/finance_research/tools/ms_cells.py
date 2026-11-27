"""Adds the Market Structure & Forward-Looking Context section to the research notebook.

``apply_upgrade(cells)`` edits a list of nbformat cells IN PLACE and is idempotent (a marker cell prevents double insertion).
Used by tools/build_notebook.py (fresh builds) and tools/add_market_structure.py (patching an existing notebook).
Existing cells are never deleted; the only edits to existing cells are small, anchored text insertions (listed in PATCHES).
"""
from __future__ import annotations

import textwrap

from nbformat.v4 import new_code_cell, new_markdown_cell

MARKER = "MS-UPGRADE"


def _src(c) -> str:
    return c["source"] if isinstance(c["source"], str) else "".join(c["source"])


def _find(cells, needle, start=0, cell_type=None) -> int:
    for i in range(start, len(cells)):
        if needle in _src(cells[i]) and (cell_type is None or cells[i]["cell_type"] == cell_type):
            return i
    raise LookupError(f"anchor not found: {needle!r}")


def _md(t):
    return new_markdown_cell(textwrap.dedent(t).strip("\n"))


def _code(t, guard=None, why=None):
    t = textwrap.dedent(t).strip("\n")
    if guard:
        t = f"if {guard}:\n{textwrap.indent(t, '    ')}\nelse:\n    skip({why!r})"
    return new_code_cell(t)


ACQUISITION = [
    _code('''
        # MS-UPGRADE - event calendar acquisition. Reuses the earnings table, SEC filings and headlines retrieved above (no duplicate
        # downloads); only FRED release dates + the Fed FOMC page are new, cached under data/raw/events and degrading to "unavailable".
        MANUAL_CAL_PATH = "config/event_calendar.csv"      # optional: earnings calls, guidance, investor days, regulatory/Treasury dates (see config/event_calendar_template.csv)
        _offline = lambda *a, **k: (_ for _ in ()).throw(EC.DataSourceError("offline fixture mode: no calendar sources"))
        EVENT_CAL = EC.get_event_calendar(
            cfg.selected_ticker, cfg, store, monitor, earnings=extras.get("earnings_dates"), sec_events=sec_events, news=news,
            close=frames[cfg.selected_ticker]["Close"] if cfg.selected_ticker in frames else None, manual_path=MANUAL_CAL_PATH,
            fred_fetcher=_offline if FIXTURES else EC.fetch_fred_release_dates, fomc_fetcher=_offline if FIXTURES else EC.fetch_fomc_calendar)
        print("Event calendar:", len(EVENT_CAL["events"]), "events |", EVENT_CAL["notes"][0])
    '''),
]

ANALYSIS = [
    _md('''
        ---
        # TASK #19B: MARKET STRUCTURE & FORWARD-LOOKING CONTEXT
        What the recent price action **measurably shows** (swing structure over ~20 / 60 / 120 sessions), where **historical** support/resistance *zones* sit,
        what the 20/50/100/200-bar moving averages look like, which **scheduled events** could change uncertainty, and how **fresh and reliable** the data is.
        Everything is descriptive: it does not predict prices, it does not treat zones as guaranteed, and indicators that disagree are shown side by side
        (section F). Prices are end-of-day/delayed - every chart carries an *as-of* banner. Settings: `cfg.ms` (see `research/config.py`).
    '''),
    new_code_cell(textwrap.dedent("""
        MS, MS_OK = None, False
        if SEL_OK:
            MS = MSR.run_market_structure(SEL, frames[SEL], cfg, store, monitor, extras=extras, sec_events=sec_events, news=news,
                                          manual_calendar_path=MANUAL_CAL_PATH, calendar=EVENT_CAL)
            MS_OK = MS.ok
            for e_ in MS.errors:
                print("COMPONENT ERROR (rest of the section continues):", e_)
            if not MS_OK:
                skip(MS.reason or "market-structure analysis produced nothing")
        else:
            skip("selected ticker has no price data")
    """).strip("\n")),
    _code('''
        sec_ = MSR.report_sections(MS)
        display(Markdown(sec_["head"]))
        display(Markdown(sec_["A"]))
        display(MS.changes.round(2))
        MS.figures["price_structure"].show()
    ''', guard="SEL_OK and MS_OK", why="market-structure analysis unavailable"),
    _code('''
        display(Markdown(sec_["B"]))
        display(Markdown("**All candidate zones found in the look-back**"))
        display(MS.zones.round(2))
    ''', guard="SEL_OK and MS_OK", why="market-structure analysis unavailable"),
    _code('''
        display(Markdown(sec_["C"]))
        MS.figures["trend"].show()
    ''', guard="SEL_OK and MS_OK", why="market-structure analysis unavailable"),
    _code('''
        display(Markdown(sec_["D"]))
        MS.figures["events"].show()
        if len(MS.events):
            display(MS.events[["Date", "Time", "Event", "Category", "Timing", "Date status", "Source", "Source URL", "Retrieved UTC", "Relevance", "Volatility note"]])
    ''', guard="SEL_OK and MS_OK", why="market-structure analysis unavailable"),
    _code('''
        display(Markdown(sec_["E"]))
        display(MS.freshness)
        display(Markdown(sec_["F"]))
    ''', guard="SEL_OK and MS_OK", why="market-structure analysis unavailable"),
]

# (anchor text to find inside an existing cell, text to insert AFTER the anchor, human description)
PATCHES = [
    ("plots as PL, fixtures as FX", ", eventcal as EC, ms_runner as MSR", "imports"),
    ('d["quality"] = QUALITY_STATUS\n', 'd["ms_rows"] = MSR.dashboard_rows(MS) if SEL_OK and "MS" in globals() and MS is not None else []   # MS-UPGRADE\n', "dashboard rows"),
    ("| CFD contract details | **you** (Deriv) | manual | `config/cfd_context.csv` |",
     "\n| Market structure: event calendar (CPI, jobs, GDP dates) | FRED release calendar | `FRED_API_KEY` | `config/event_calendar.csv` |"
     "\n| Market structure: FOMC dates | federalreserve.gov calendar page | nothing (page layout may change) | `config/event_calendar.csv` |"
     "\n| Market structure: calls, guidance, investor days, regulatory/Treasury dates | **you** | manual | `config/event_calendar.csv` |", "component table"),
    ("dash.to_csv(rep / f\"dashboard_{SEL}_{stamp}.csv\")\n",
     "if SEL_OK and \"MS\" in globals() and MS is not None:   # MS-UPGRADE: timestamped market-structure report, tables and charts\n"
     "    print(\"Market-structure files:\", [p_.name for p_ in MSR.save_outputs(MS, rep, stamp)])\n", "export"),
]
JOURNAL_BEFORE = ("display(entry.T.rename(",
                  "if SEL_OK and \"MS\" in globals() and MS is not None:   # MS-UPGRADE: auto-fill from market structure (never overwrites your text)\n"
                  "    _m = J.merge_market_structure({k: entry.iloc[0][k] for k in (\"quantitative_findings\", \"news_events\", \"contradictory_evidence\", \"unresolved_questions\")},\n"
                  "                                  MSR.journal_fields(MS))\n"
                  "    for _k, _v in _m.items():\n"
                  "        entry[_k] = _v\n")


def apply_upgrade(cells: list) -> dict:
    """Edit ``cells`` in place. Returns a small report of what was done."""
    if any(MARKER in _src(c) for c in cells):
        return {"status": "already upgraded", "inserted": 0, "patched": []}
    done = []
    # patches first (positions of later anchors are unaffected because they only change text inside cells)
    for anchor, add, label in PATCHES:
        try:
            i = _find(cells, anchor)
        except LookupError:
            done.append(f"{label}: ANCHOR NOT FOUND (skipped)")
            continue
        cells[i]["source"] = _src(cells[i]).replace(anchor, anchor + add, 1)
        done.append(label)
    try:
        i = _find(cells, JOURNAL_BEFORE[0])
        cells[i]["source"] = _src(cells[i]).replace(JOURNAL_BEFORE[0], JOURNAL_BEFORE[1] + JOURNAL_BEFORE[0], 1)
        done.append("journal")
    except LookupError:
        done.append("journal: ANCHOR NOT FOUND (skipped)")
    # overview table row (optional cosmetic)
    try:
        i = _find(cells, "| 17-20 | News & events", cell_type="markdown")
        cells[i]["source"] = _src(cells[i]).replace("| 17-20 | News & events",
                                                    "| 19B | **Market Structure & Forward-Looking Context** (price structure, support/resistance zones, moving averages, event calendar, freshness) |\n| 17-20 | News & events", 1)
    except LookupError:
        pass
    # new cells
    acq_at = _find(cells, "manual_events = E.load_manual_events", cell_type="code") + 1
    for k, c in enumerate(ACQUISITION):
        cells.insert(acq_at + k, c)
    sec_at = _find(cells, "# TASK #20: CFD RESEARCH CONTEXT", cell_type="markdown")
    for k, c in enumerate(ANALYSIS):
        cells.insert(sec_at + k, c)
    return {"status": "upgraded", "inserted": len(ACQUISITION) + len(ANALYSIS), "patched": done}
