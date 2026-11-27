"""Raw / processed data storage, caching, and safe merging.

Rules implemented here
* Raw downloads are written once, to a timestamped file, and are never overwritten.
* An append-only manifest (data/raw/manifest.csv) records every retrieval (source, time, rows, hash).
* Cache hits are decided from the manifest + a per-category max age.
* Processed files are rebuilt from validated data; the previous version is archived (never silently overwritten).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Tuple

import pandas as pd

from .config import ResearchConfig

MANIFEST_COLUMNS = ["retrieved_utc", "category", "name", "source", "path", "rows", "latest_obs", "sha256", "note"]
RAW_CATEGORIES = ("prices", "fundamentals", "macro", "news", "events")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name)


class DataStore:
    def __init__(self, cfg: ResearchConfig):
        self.cfg = cfg
        self.root = cfg.path()
        for sub in [*(f"raw/{c}" for c in RAW_CATEGORIES), "processed", "processed/archive", "reports"]:
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.root / "raw" / "manifest.csv"

    # ------------------------------------------------------------------ manifest
    def manifest(self) -> pd.DataFrame:
        if not self.manifest_path.exists():
            return pd.DataFrame(columns=MANIFEST_COLUMNS)
        return pd.read_csv(self.manifest_path)

    def _append_manifest(self, row: dict) -> None:
        df = pd.DataFrame([{c: row.get(c) for c in MANIFEST_COLUMNS}])
        df.to_csv(self.manifest_path, mode="a", header=not self.manifest_path.exists(), index=False)

    # ------------------------------------------------------------------ raw writes
    def _unique_path(self, category: str, name: str, source: str, ext: str, ts: datetime) -> Path:
        base = self.root / "raw" / category / f"{_safe(name)}__{_safe(source)}__{_stamp(ts)}"
        p = base.with_suffix(ext)
        i = 1
        while p.exists():  # never overwrite
            p = Path(f"{base}_{i}{ext}")
            i += 1
        return p

    def save_raw_frame(self, category: str, name: str, source: str, df: pd.DataFrame, note: str = "") -> Path:
        ts = utc_now()
        p = self._unique_path(category, name, source, ".csv", ts)
        df.to_csv(p)
        latest = None
        if len(df.index) and isinstance(df.index, pd.DatetimeIndex):
            latest = str(df.index.max().date())
        self._append_manifest({"retrieved_utc": ts.isoformat(), "category": category, "name": name, "source": source,
                               "path": str(p), "rows": len(df), "latest_obs": latest,
                               "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "note": note})
        return p

    def save_raw_json(self, category: str, name: str, source: str, obj: Any, note: str = "") -> Path:
        ts = utc_now()
        p = self._unique_path(category, name, source, ".json", ts)
        p.write_text(json.dumps(obj), encoding="utf-8")
        self._append_manifest({"retrieved_utc": ts.isoformat(), "category": category, "name": name, "source": source,
                               "path": str(p), "rows": None, "latest_obs": None,
                               "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "note": note})
        return p

    # ------------------------------------------------------------------ cache reads
    def _latest_entry(self, category: str, name: str, source: Optional[str]) -> Optional[pd.Series]:
        m = self.manifest()
        if m.empty:
            return None
        m = m[(m.category == category) & (m.name == name)]
        if source:
            m = m[m.source == source]
        m = m.assign(path=m.path.map(self._resolve_path))        # portable: manifests written on Windows use backslashes
        m = m[m.path.notna()]
        if m.empty:
            return None
        m = m.assign(_t=pd.to_datetime(m.retrieved_utc, utc=True)).sort_values("_t")
        return m.iloc[-1]

    def _resolve_path(self, p) -> Optional[str]:
        """Existing file for a manifest path, or None. Accepts Windows separators and a relocated data directory."""
        parts = str(p).replace("\\", "/").split("/")
        direct = Path(*parts) if parts else None
        if direct is not None and direct.exists():
            return str(direct)
        if "raw" in parts:                                              # re-anchor under this store's root
            alt = self.root.joinpath(*parts[len(parts) - 1 - parts[::-1].index("raw"):])
            if alt.exists():
                return str(alt)
        return None

    def cached_frame(self, category: str, name: str, source: Optional[str] = None,
                     max_age_hours: Optional[float] = None) -> Optional[Tuple[pd.DataFrame, dict]]:
        """Return (frame, meta) of the newest raw snapshot if it is younger than max_age_hours."""
        e = self._latest_entry(category, name, source)
        if e is None:
            return None
        age_h = (utc_now() - pd.to_datetime(e.retrieved_utc, utc=True)).total_seconds() / 3600
        if max_age_hours is not None and (self.cfg.force_refresh or age_h > max_age_hours):
            return None
        df = pd.read_csv(e.path, index_col=0, parse_dates=True)
        return df, {"source": e.source, "retrieved_utc": e.retrieved_utc, "path": e.path, "age_hours": age_h, "from_cache": True}

    def cached_json(self, category: str, name: str, source: Optional[str] = None,
                    max_age_hours: Optional[float] = None) -> Optional[Tuple[Any, dict]]:
        e = self._latest_entry(category, name, source)
        if e is None:
            return None
        age_h = (utc_now() - pd.to_datetime(e.retrieved_utc, utc=True)).total_seconds() / 3600
        if max_age_hours is not None and (self.cfg.force_refresh or age_h > max_age_hours):
            return None
        obj = json.loads(Path(e.path).read_text(encoding="utf-8"))
        return obj, {"source": e.source, "retrieved_utc": e.retrieved_utc, "path": e.path, "age_hours": age_h, "from_cache": True}

    def stale_fallback_frame(self, category: str, name: str) -> Optional[Tuple[pd.DataFrame, dict]]:
        """Newest snapshot regardless of age (used only when live retrieval fails; caller must label it)."""
        return self.cached_frame(category, name, None, max_age_hours=None)

    # ------------------------------------------------------------------ processed
    def processed_path(self, name: str) -> Path:
        return self.root / "processed" / f"{_safe(name)}.csv"

    def load_processed(self, name: str) -> Optional[pd.DataFrame]:
        p = self.processed_path(name)
        return pd.read_csv(p, index_col=0, parse_dates=True) if p.exists() else None

    def save_processed(self, name: str, df: pd.DataFrame) -> Path:
        p = self.processed_path(name)
        if p.exists():  # archive instead of overwrite
            arch = self.root / "processed" / "archive" / f"{_safe(name)}__{_stamp(utc_now())}.csv"
            p.replace(arch)
        df.to_csv(p)
        return p


# ---------------------------------------------------------------------- validation + merge
PRICE_COLS = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]


def validate_price_frame(df: pd.DataFrame) -> Tuple[bool, list]:
    """Hard checks a *new* price frame must pass before it may be merged."""
    problems = []
    if df is None or df.empty:
        return False, ["empty frame"]
    if not isinstance(df.index, pd.DatetimeIndex):
        problems.append("index is not DatetimeIndex")
    if "Close" not in df.columns:
        problems.append("missing Close column")
    else:
        close = pd.to_numeric(df["Close"], errors="coerce")
        if close.notna().mean() < 0.5:
            problems.append("more than 50% of Close values are non-numeric/missing")
        if (close.dropna() <= 0).mean() > 0.01:
            problems.append("more than 1% non-positive Close values")
    if isinstance(df.index, pd.DatetimeIndex) and df.index.max() > pd.Timestamp.now() + pd.Timedelta(days=2):
        problems.append("dates in the future")
    return (len(problems) == 0), problems


def merge_prices(old: Optional[pd.DataFrame], new: pd.DataFrame, rel_tol: float = 1e-4) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Merge validated new data into existing processed history.

    * Rows only in `old` are preserved (history is never dropped).
    * On overlapping dates the new provider value wins, but every changed Close is returned in
      `revisions` (date, column, old, new) so restatements (splits / dividends / vendor fixes) are visible.
    """
    new = new[~new.index.duplicated(keep="last")].sort_index()
    if old is None or old.empty:
        return new, pd.DataFrame(columns=["date", "column", "old", "new"])
    old = old[~old.index.duplicated(keep="last")].sort_index()
    overlap = old.index.intersection(new.index)
    rev = []
    for col in [c for c in ("Close", "Adj Close", "Volume") if c in old.columns and c in new.columns]:
        a, b = old.loc[overlap, col], new.loc[overlap, col]
        diff = ((a - b).abs() > rel_tol * a.abs().clip(lower=1e-12)) & a.notna() & b.notna()
        for d in overlap[diff.values]:
            rev.append({"date": d, "column": col, "old": a[d], "new": b[d]})
    kept_old = old.loc[old.index.difference(new.index)]
    merged = pd.concat([kept_old.reindex(columns=new.columns), new]).sort_index()
    return merged, pd.DataFrame(rev, columns=["date", "column", "old", "new"])
