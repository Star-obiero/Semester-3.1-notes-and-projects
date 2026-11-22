"""Data Freshness Monitor: one record per dataset, including failures."""
from __future__ import annotations

from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import List, Optional

import numpy as np
import pandas as pd

DELAY_CLASSES = ("Realtime", "Delayed", "End-of-day", "Historical", "Latest reported quarter",
                 "Latest filing publication", "Latest macro observation", "Unavailable")


@dataclass
class FreshnessRecord:
    dataset: str
    source: str
    retrieved_utc: Optional[str]
    latest_observation: Optional[str]
    reporting_period: Optional[str] = None
    publication_date: Optional[str] = None
    frequency: str = ""
    delay_class: str = "Unavailable"
    quality_status: str = "n/a"          # OK / WARN / FAIL / n/a
    error_status: str = "none"
    from_cache: bool = False
    note: str = ""


class FreshnessMonitor:
    def __init__(self, stale_after_business_days: int = 4):
        self.records: List[FreshnessRecord] = []
        self.stale_days = stale_after_business_days

    def add(self, **kw) -> FreshnessRecord:
        rec = FreshnessRecord(**kw)
        # a dataset is represented once: newest record replaces an older one of the same name
        self.records = [r for r in self.records if r.dataset != rec.dataset]
        self.records.append(rec)
        return rec

    def add_failure(self, dataset: str, source: str, error: str, frequency: str = "") -> FreshnessRecord:
        return self.add(dataset=dataset, source=source, retrieved_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        latest_observation=None, frequency=frequency, delay_class="Unavailable",
                        quality_status="FAIL", error_status=str(error)[:300])

    def business_day_lag(self, latest: pd.Timestamp) -> int:
        if latest is None or pd.isna(latest):
            return -1
        return int(np.busday_count(pd.Timestamp(latest).date(), pd.Timestamp.now().date()))

    def classify_price(self, latest: pd.Timestamp, frequency: str) -> str:
        lag = self.business_day_lag(latest)
        if lag < 0:
            return "Unavailable"
        # We never claim 'Realtime': free sources deliver end-of-day or delayed bars.
        if frequency in ("1wk", "1mo"):
            return "End-of-day" if lag <= 10 else "Historical"
        return "End-of-day" if lag <= self.stale_days else "Historical"

    def table(self) -> pd.DataFrame:
        if not self.records:
            return pd.DataFrame()
        return pd.DataFrame([asdict(r) for r in self.records]).sort_values("dataset").reset_index(drop=True)

    def failures(self) -> pd.DataFrame:
        t = self.table()
        return t[t.error_status != "none"] if not t.empty else t
