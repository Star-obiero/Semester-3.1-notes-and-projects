"""CFD research context: a MANUAL checklist for contract specifics. No broker connectivity, no orders, no leverage advice."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

CFD_FIELDS = ["Instrument (as named on Deriv)", "Underlying ticker", "Contract size", "Spread (typical / at time of check)",
              "Margin requirement", "Leverage offered", "Overnight financing (long / short)", "Trading hours (platform)",
              "Minimum trade size", "Execution conditions (slippage, gaps, requotes)",
              "Corporate action treatment (dividends, splits)", "Date verified", "Verified by / source page"]

GENERAL_NOTES = [
    "CFD quotes are the broker's prices derived from the underlying; they can differ from the exchange price, especially outside US cash-session hours.",
    "Contract specifications are instrument-specific and can change; do NOT assume values from one instrument apply to another.",
    "Overnight financing, spread and margin can change by instrument, date and account type - record them at the time you research.",
    "Dividends and splits are handled by the broker's CFD rules (adjustments/credits/debits); check the rule for each instrument.",
    "Historical analytics in this notebook use underlying stock data, not CFD quote history from the broker.",
]


def cfd_template(ticker: str) -> pd.DataFrame:
    return pd.DataFrame({"Field": CFD_FIELDS, "Value (enter manually from Deriv)": [None] * len(CFD_FIELDS)}).assign(Underlying=ticker)[
        ["Underlying", "Field", "Value (enter manually from Deriv)"]]


def load_cfd_context(path: str, ticker: str) -> pd.DataFrame:
    """Load your filled-in CSV if present; otherwise return the blank template. Blank values are shown as NOT VERIFIED."""
    p = Path(path)
    if p.is_file():
        df = pd.read_csv(p)
        if "Underlying" in df and ticker in set(df["Underlying"]):
            df = df[df["Underlying"] == ticker]
    else:
        df = cfd_template(ticker)
    vcol = df.columns[-1]
    df = df.copy()
    df["Status"] = df[vcol].map(lambda v: "NOT VERIFIED - fill in from Deriv" if pd.isna(v) or str(v).strip() == "" else "entered manually")
    return df


def save_cfd_template(path: str, tickers) -> Path:
    p = Path(path)
    if p.exists():  # never overwrite the user's filled-in file
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    pd.concat([cfd_template(t) for t in tickers]).to_csv(p, index=False)
    return p
