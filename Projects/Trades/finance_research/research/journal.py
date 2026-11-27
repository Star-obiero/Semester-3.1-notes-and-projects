"""Research journal: append-only CSV so conclusions cannot be edited after the fact (reduces hindsight bias)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

import numpy as np
import pandas as pd

JOURNAL_FIELDS = ["entry_id", "created_utc", "date", "ticker", "market_context", "quantitative_findings", "fundamental_findings",
                  "valuation_findings", "news_events", "bullish_evidence", "bearish_evidence", "risks", "contradictory_evidence",
                  "unresolved_questions", "research_conclusion", "invalidation_conditions", "price_at_entry", "benchmark_at_entry"]


def new_entry(ticker: str, **fields) -> pd.DataFrame:
    row = {k: "" for k in JOURNAL_FIELDS}
    row.update({k: v for k, v in fields.items() if k in JOURNAL_FIELDS})
    unknown = set(fields) - set(JOURNAL_FIELDS)
    if unknown:
        raise ValueError(f"unknown journal fields: {sorted(unknown)}")
    now = datetime.now(timezone.utc)
    row.update(ticker=ticker, created_utc=now.isoformat(timespec="seconds"),
               date=fields.get("date") or now.date().isoformat(),
               entry_id=f"{ticker}-{now.strftime('%Y%m%dT%H%M%S')}")
    return pd.DataFrame([row], columns=JOURNAL_FIELDS)


def append_entry(entry: pd.DataFrame, path: str) -> Path:
    """Append only. Refuses duplicate entry_id so nothing is silently replaced."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        existing = pd.read_csv(p)
        if set(entry["entry_id"]) & set(existing["entry_id"]):
            raise ValueError("entry_id already exists - journal entries are append-only")
    entry.to_csv(p, mode="a", header=not p.exists(), index=False)
    return p


def load_journal(path: str) -> pd.DataFrame:
    p = Path(path)
    return pd.read_csv(p) if p.exists() else pd.DataFrame(columns=JOURNAL_FIELDS)


def evaluate_entries(journal: pd.DataFrame, prices: pd.DataFrame, benchmark: Optional[pd.Series] = None,
                     horizons=(5, 20, 60)) -> pd.DataFrame:
    """Forward returns after each entry date (first close strictly AFTER the entry date is NOT used: entry price is the
    last close on/before the entry date). Horizons not yet elapsed are 'pending', never extrapolated."""
    rows = []
    for _, e in journal.iterrows():
        t = e["ticker"]
        if t not in prices:
            rows.append({"entry_id": e["entry_id"], "ticker": t, "note": "no price data"})
            continue
        px = prices[t].dropna()
        d = pd.Timestamp(e["date"])
        base = px[px.index <= d]
        out = {"entry_id": e["entry_id"], "ticker": t, "entry_date": d.date(), "conclusion": str(e["research_conclusion"])[:80]}
        if base.empty:
            out["note"] = "no price on/before entry date"
            rows.append(out)
            continue
        p0, i0 = base.iloc[-1], len(base) - 1
        for h in horizons:
            if i0 + h < len(px):
                r = px.iloc[i0 + h] / p0 - 1
                out[f"+{h}d %"] = r * 100
                if benchmark is not None:
                    b = benchmark.dropna()
                    bb = b[b.index <= d]
                    if len(bb) and len(b) > len(bb) - 1 + h:
                        out[f"+{h}d vs bench (pp)"] = (r - (b.iloc[len(bb) - 1 + h] / bb.iloc[-1] - 1)) * 100
            else:
                out[f"+{h}d %"] = "pending"
        rows.append(out)
    return pd.DataFrame(rows)


def merge_market_structure(fields: dict, ms: Optional[Dict[str, str]]) -> dict:
    """Append auto-generated market-structure text (ms_runner.journal_fields) to journal entry kwargs without overwriting
    anything the researcher typed. Returns a new dict."""
    out = dict(fields)
    if not ms:
        return out
    pairs = {"quantitative_findings": "quantitative_findings_ms", "news_events": "news_events_ms",
             "contradictory_evidence": "contradictory_evidence_ms", "unresolved_questions": "unresolved_questions_ms"}
    for dst, src in pairs.items():
        add = ms.get(src, "")
        if add:
            cur = str(out.get(dst, "") or "")
            out[dst] = (cur + " | " if cur else "") + "[market structure] " + add
    return out
