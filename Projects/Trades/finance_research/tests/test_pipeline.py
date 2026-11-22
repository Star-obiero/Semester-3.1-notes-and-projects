import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import numpy as np, pandas as pd, pytest, requests

from research.config import ResearchConfig
from research.storage import DataStore, merge_prices, validate_price_frame
from research.freshness import FreshnessMonitor
from research import analytics as A, volume as V, quality as Q, prices as P, macro as M, fundamentals as F
from research import valuation as VAL, journal as J, events as E, fixtures as FX
from research.http import DataSourceError, http_get


def cfg_for(tmp_path, **kw):
    c = ResearchConfig(tickers=["AAA", "BBB"], selected_ticker="AAA", benchmark="^GSPC", data_dir=str(tmp_path / "data"),
                       start_date="2020-01-01", http_retries=0, **kw)
    c.validate()
    return c


# ----------------------------------------------------------------- analytics
def test_returns_not_filled_and_label_based_normalisation():
    idx = pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03", "2020-01-06"])
    px = pd.DataFrame({"a": [100, 110, np.nan, 121], "b": [np.nan, 50, 55, 60.5]}, index=idx)
    r = A.simple_returns(px)
    assert np.isnan(r["a"].iloc[2]) and np.isnan(r["a"].iloc[3])          # gap must not create a fake return
    n = A.normalize_prices(px)
    assert n["a"].iloc[0] == 1 and n["b"].iloc[1] == 1                     # rebased at FIRST VALID obs per column
    assert n["a"].iloc[3] == pytest.approx(1.21)


def test_unsorted_input_is_sorted_before_returns():
    s = pd.Series([121.0, 100.0, 110.0], index=pd.to_datetime(["2020-01-03", "2020-01-01", "2020-01-02"]))
    r = A.simple_returns(s).dropna()
    assert list(r.round(4)) == [0.10, 0.10]


def test_performance_and_drawdown_known_values():
    idx = pd.bdate_range("2020-01-01", periods=5)
    p = pd.Series([100, 120, 90, 108, 130], index=idx)
    md = A.max_drawdown(p)
    assert md["max_drawdown"] == pytest.approx(-0.25) and md["peak"] == idx[1] and md["trough"] == idx[2] and md["recovery"] == idx[4]
    t = A.performance_table(p.to_frame("x"), 252).loc["x"]
    assert t["Total return %"] == pytest.approx(30.0)
    assert t["CAGR %"] == pytest.approx(((1.3) ** (252 / 4) - 1) * 100)
    assert t["Best day %"] == pytest.approx((130 / 108 - 1) * 100) and t["Worst day %"] == pytest.approx(-25.0)


def test_downside_vol_ignores_upside():
    r = pd.Series([0.1, 0.2, 0.3])
    assert A.downside_volatility(r, 252) == 0.0


def test_benchmark_alignment_and_correlation():
    a = pd.Series(np.linspace(100, 130, 100), index=pd.bdate_range("2020-01-01", periods=100))
    b = a.iloc[10:] * 2
    out = A.benchmark_comparison(a, b, 20, 20, 252)
    assert out["ok"] and out["start"] == b.index[0]
    assert out["correlation"] == pytest.approx(1.0)
    assert not A.benchmark_comparison(a, b.iloc[:1], 20, 20, 252)["ok"]


# ----------------------------------------------------------------- volume
def test_rvol_excludes_current_bar_and_handles_zero_baseline():
    vol = pd.Series([100.0] * 20 + [300.0, 0.0] + [0.0] * 20)
    t = V.relative_volume(vol, 20)
    assert t["RVOL"].iloc[20] == pytest.approx(3.0)                        # baseline excludes the spike itself
    assert t["RVOL"].iloc[:20].isna().all()
    zero_base = V.relative_volume(pd.Series([0.0] * 25), 20)
    assert zero_base["RVOL"].isna().all()                                  # no inf, no 0


def test_obv_ad_cmf():
    idx = pd.bdate_range("2020-01-01", periods=5)
    df = pd.DataFrame({"Open": 10, "High": [11, 11, 10, 12, 12], "Low": [9, 9, 10, 10, 10],
                       "Close": [10, 11, 10, 11, 11], "Volume": [100, 200, 300, 400, 500]}, index=idx, dtype=float)
    obv = V.on_balance_volume(df["Close"], df["Volume"])
    assert list(obv) == [0, 200, -100, 300, 300]
    ad = V.accumulation_distribution(df)
    assert ad["ZeroRangeOrMissing"].iloc[2] and ad["MoneyFlowVolume"].iloc[2] == 0   # H==L candle handled safely
    assert ad["CLV"].iloc[1] == pytest.approx(1.0)
    cmf = V.chaikin_money_flow(df, 3)
    assert cmf.iloc[:2].isna().all() and cmf.dropna().between(-1, 1).all()
    assert ad["ADL"].isna().sum() == 0


# ----------------------------------------------------------------- storage / merge
def test_raw_never_overwritten_and_cache(tmp_path):
    cfg = cfg_for(tmp_path)
    st = DataStore(cfg)
    df = FX.synthetic_prices("AAA", "2020-01-01", "2020-03-01")
    p1 = st.save_raw_frame("prices", "AAA", "yahoo", df)
    p2 = st.save_raw_frame("prices", "AAA", "yahoo", df)
    assert p1 != p2 and p1.exists() and p2.exists()
    m = st.manifest()
    assert len(m) == 2 and m.sha256.notna().all()
    hit = st.cached_frame("prices", "AAA", max_age_hours=1)
    assert hit is not None and hit[1]["from_cache"]
    cfg.force_refresh = True
    assert st.cached_frame("prices", "AAA", max_age_hours=1) is None


def test_processed_is_archived_not_overwritten(tmp_path):
    st = DataStore(cfg_for(tmp_path))
    df = FX.synthetic_prices("AAA", "2020-01-01", "2020-02-01")
    st.save_processed("x", df)
    st.save_processed("x", df.iloc[:5])
    assert len(list((st.root / "processed" / "archive").glob("x__*.csv"))) == 1


def test_merge_keeps_history_and_logs_revisions():
    old = FX.synthetic_prices("AAA", "2020-01-01", "2020-03-01")
    new = old.iloc[20:].copy()
    new.iloc[0, new.columns.get_loc("Close")] *= 1.5                       # vendor restatement
    merged, rev = merge_prices(old, new)
    assert merged.index.equals(old.index)                                  # earlier rows preserved
    assert len(rev) == 1 and rev.iloc[0]["column"] == "Close"


def test_validate_rejects_bad_frames():
    assert validate_price_frame(pd.DataFrame())[0] is False
    bad = pd.DataFrame({"Close": [-1.0, -2.0, -3.0]}, index=pd.bdate_range("2020-01-01", periods=3))
    assert validate_price_frame(bad)[0] is False


# ----------------------------------------------------------------- acquisition + failure handling
def test_provider_fallback_and_total_failure(tmp_path):
    cfg = cfg_for(tmp_path)
    st, mon = DataStore(cfg), FreshnessMonitor()
    def boom(sym, c): raise DataSourceError("HTTP 429")
    df, info = P.get_prices("AAA", cfg, st, mon, providers={"yahoo": boom, "stooq": FX.fixture_price_provider})
    assert info["ok"] and info["source"] == "stooq" and "yahoo" in info["errors"][0]
    rec = [r for r in mon.records if r.dataset == "Prices: AAA"][0]
    assert rec.quality_status == "WARN" and "429" in rec.error_status
    # everything fails, nothing cached for BBB -> clear failure, empty frame, no exception, nothing fabricated
    df2, info2 = P.get_prices("BBB", cfg, st, mon, providers={"yahoo": boom, "stooq": boom})
    assert df2.empty and not info2["ok"]
    rec2 = [r for r in mon.records if r.dataset == "Prices: BBB"][0]
    assert rec2.quality_status == "FAIL" and rec2.delay_class == "Unavailable"


def test_stale_cache_used_only_when_live_fails_and_is_labelled(tmp_path):
    cfg = cfg_for(tmp_path)
    st, mon = DataStore(cfg), FreshnessMonitor()
    P.get_prices("AAA", cfg, st, mon, providers={"yahoo": FX.fixture_price_provider})
    cfg.force_refresh = True
    def boom(sym, c): raise DataSourceError("offline")
    df, info = P.get_prices("AAA", cfg, st, mon, providers={"yahoo": boom, "stooq": boom})
    assert info["ok"] and info["from_cache"]
    rec = [r for r in mon.records if r.dataset == "Prices: AAA"][0]
    assert "LIVE RETRIEVAL FAILED" in rec.note and rec.quality_status == "WARN"


def test_http_failure_is_a_clear_error(monkeypatch):
    def raise_(*a, **k): raise requests.ConnectionError("no route")
    monkeypatch.setattr(requests, "get", raise_)
    with pytest.raises(DataSourceError):
        http_get("https://example.invalid/x", retries=0)


def test_macro_failure_isolated_per_series(tmp_path):
    cfg = cfg_for(tmp_path)
    cfg.macro_series = {k: v for k, v in list(cfg.macro_series.items())[:3]}
    st, mon = DataStore(cfg), FreshnessMonitor()
    def fetch(sid, c):
        if sid == "PCEPI": raise DataSourceError("HTTP 500")
        return FX.fixture_fred(sid, c)
    out = M.get_macro(cfg, st, mon, fetcher=fetch)
    assert set(out) == {"CPIAUCSL", "FEDFUNDS"}
    summ = M.macro_summary(out, cfg, mon)
    bad = summ[summ.Indicator.str.contains("PCE")].iloc[0]
    assert bad["Source"] == "UNAVAILABLE" and pd.isna(bad["Latest value"])   # not zero, not invented


def test_sec_requires_user_agent_and_degrades(tmp_path):
    cfg = cfg_for(tmp_path)
    st, mon = DataStore(cfg), FreshnessMonitor()
    res = F.get_fundamentals("AAA", cfg, st, mon)    # real fetchers, no SEC_USER_AGENT -> must fail cleanly (no network call)
    assert not res["ok"]
    r = [x for x in mon.records if x.dataset == "Fundamentals: AAA"][0]
    assert "SEC_USER_AGENT" in r.error_status and r.delay_class == "Unavailable"


# ----------------------------------------------------------------- fundamentals parsing
@pytest.fixture
def parsed():
    return F.parse_companyfacts(FX.synthetic_companyfacts())


def test_quarter_derivation_from_ytd_and_fy(parsed):
    q = parsed["quarterly"]
    assert not q.empty
    # revenue Q4 is NOT reported discretely -> must be derived (FY - 9M)
    m = parsed["meta_q"]
    assert any("Revenue" in d for d in m["derived"])
    # every fiscal year should have 4 quarters for revenue and the 4 quarters must sum to the FY value
    a = parsed["annual"]["Revenue"]
    fy_end = a.index[-1]
    qs = q["Revenue"][(q.index > fy_end - pd.DateOffset(years=1)) & (q.index <= fy_end)]
    assert len(qs) == 4 and qs.sum() == pytest.approx(a.iloc[-1])
    # operating cash flow is YTD in filings -> derived discrete quarters sum to FY too
    qo = q["Operating cash flow"][(q.index > fy_end - pd.DateOffset(years=1)) & (q.index <= fy_end)]
    assert len(qo) == 4 and qo.sum() == pytest.approx(parsed["annual"]["Operating cash flow"].iloc[-1])


def test_ttm_requires_contiguity_and_missing_reported(parsed):
    q = F.add_derived(parsed["quarterly"])
    t = F.ttm(q, "Revenue")
    assert t.dropna().iloc[-1] == pytest.approx(parsed["annual"]["Revenue"].iloc[-1])
    gap = q.drop(q.index[-3])                                              # remove a quarter -> TTM must be NaN there
    assert F.ttm(gap, "Revenue").iloc[-1] != F.ttm(gap, "Revenue").iloc[-1]
    assert "D&A" not in parsed["missing"]
    js = FX.synthetic_companyfacts()
    del js["facts"]["us-gaap"]["GrossProfit"]
    p2 = F.parse_companyfacts(js)
    assert "Gross profit" in p2["missing"]
    tbl = F.comparison_table(p2)
    assert tbl.loc["Gross profit", "Note"].startswith("UNAVAILABLE") and np.isnan(tbl.loc["Gross profit", "Latest Q"])


def test_q4_fallback_without_ytd_facts():
    p = F.parse_companyfacts(FX.synthetic_companyfacts(ytd_income=False))
    q, a = p["quarterly"]["Revenue"], p["annual"]["Revenue"]
    fy_end = a.index[-1]
    qs = q[(q.index > fy_end - pd.DateOffset(years=1)) & (q.index <= fy_end)]
    assert len(qs) == 4 and qs.sum() == pytest.approx(a.iloc[-1])


def test_comparison_table_and_metrics(parsed):
    tbl = F.comparison_table(parsed)
    assert tbl.attrs["prior_year_q"] is not None
    assert tbl.loc["Gross margin %", "Latest Q"] == pytest.approx(42.0, abs=0.1)
    assert tbl.loc["Free cash flow", "Latest Q"] == pytest.approx(tbl.loc["Operating cash flow", "Latest Q"] - tbl.loc["Capex", "Latest Q"])
    assert tbl.loc["Revenue", "YoY %"] > 0


def test_full_fundamentals_flow_with_fixture_fetchers_and_filings(tmp_path):
    cfg = cfg_for(tmp_path)
    st, mon = DataStore(cfg), FreshnessMonitor()
    res = F.get_fundamentals("AAA", cfg, st, mon, fetchers=FX.fixture_sec_fetchers(["AAA", "BBB"]))
    assert res["ok"] and not res["metadata"].empty
    ev = res["filings"]
    assert set(ev.Category) >= {"Earnings", "Management changes"} and not ev.Headline.str.startswith("4 filing").any()
    assert (ev.Status == "Verified (official filing)").all()
    fr = mon.table().set_index("dataset")
    assert fr.loc["Fundamentals: AAA", "delay_class"] == "Latest reported quarter"
    # second call must come from cache (no re-fetch)
    calls = {"n": 0}
    fx = FX.fixture_sec_fetchers(["AAA"]); orig = fx["facts"]
    fx["facts"] = lambda cik, c: (calls.__setitem__("n", calls["n"] + 1), orig(cik, c))[1]
    F.get_fundamentals("AAA", cfg, st, mon, fetchers=fx)
    assert calls["n"] == 0


# ----------------------------------------------------------------- valuation
def test_dcf_closed_form_and_guards():
    r = VAL.dcf_value(100.0, 0.0, 1, 0.10, 0.0, 0.0, 10.0)
    assert r["per_share"] == pytest.approx((100 / 1.1 + (100 / 0.10) / 1.1) / 10)
    assert not VAL.dcf_value(100, 0.05, 5, 0.03, 0.04, 0, 1)["ok"]


def test_valuation_marks_missing_not_zero(parsed, tmp_path):
    cfg = cfg_for(tmp_path)
    st, mon = DataStore(cfg), FreshnessMonitor()
    res = F.get_fundamentals("AAA", cfg, st, mon, fetchers=FX.fixture_sec_fetchers(["AAA"]))
    v = VAL.valuation_metrics(150.0, "2025-01-31", res)
    assert v.loc["Market cap", "Value"] == pytest.approx(150 * 16e9)
    fw = v.loc["Forward P/E"]
    assert pd.isna(fw["Value"]) and fw["Unavailable because"]
    d = VAL.run_dcf(res, 150.0, cfg.dcf)
    assert d["ok"] and d["scenarios"].shape[0] == 3 and d["sensitivity"].shape == (5, 5)
    bear, bull = d["scenarios"].loc["bear", "Intrinsic value / share"], d["scenarios"].loc["bull", "Intrinsic value / share"]
    assert bull > bear


# ----------------------------------------------------------------- quality, journal, events
def test_quality_report_flags_without_deleting():
    df = FX.synthetic_prices("AAA", "2020-01-01", "2020-06-01")
    bad = pd.concat([df, df.iloc[[5]]]).sort_index()
    bad.iloc[10, bad.columns.get_loc("Close")] = -3.0
    summ, det = Q.quality_report({"AAA": bad})
    r = summ.loc["AAA"]
    assert r["Duplicate dates"] == 2 and r["Non-positive prices"] == 1 and r["Status"] == "FAIL"
    assert len(bad) == len(df) + 1                                         # nothing deleted
    af = Q.analysis_frame(bad)
    assert af["Close"].isna().sum() >= 1 and (af["Close"].dropna() > 0).all()


def test_journal_append_only_and_pending(tmp_path):
    path = tmp_path / "j.csv"
    e = J.new_entry("AAA", date="2020-02-03", research_conclusion="x")
    J.append_entry(e, str(path))
    with pytest.raises(ValueError):
        J.append_entry(e, str(path))
    with pytest.raises(ValueError):
        J.new_entry("AAA", bogus="x")
    px = FX.synthetic_prices("AAA", "2020-01-01", "2020-03-01")[["Close"]].rename(columns={"Close": "AAA"})
    ev = J.evaluate_entries(J.load_journal(str(path)), px)
    assert ev.loc[0, "+5d %"] != "pending" and ev.loc[0, "+60d %"] == "pending"


def test_categorise_and_manual_csv(tmp_path):
    assert E.categorize_headline("Apple CEO steps down") == "Management changes"
    p = tmp_path / "n.csv"
    p.write_text("Date,Ticker,Source,Category,Headline\n2025-01-01,AAA,me,Earnings,Something\n")
    df = E.load_manual_events(str(p))
    assert df.loc[0, "Status"].startswith("Unverified")


def test_event_price_context_respects_release_time():
    idx = pd.bdate_range("2025-01-27", "2025-02-07")
    closes = pd.DataFrame({"AAA": 100 * (1 + 0.01) ** np.arange(len(idx))}, index=idx)
    closes.loc["2025-01-31", "AAA"] = closes.loc["2025-01-30", "AAA"] * 0.90          # -10% on Fri 31 Jan
    mk = lambda ts: pd.DataFrame([{"Date": pd.Timestamp(ts, tz="UTC"), "Ticker": "AAA"}])
    # Thu 30 Jan 21:30 UTC = 16:30 ET (after close): reaction is Friday's -10%, NOT Thursday's +1%
    after = E.attach_price_context(mk("2025-01-30 21:30"), closes)["Financial context"].iloc[0]
    assert "after close" in after and "-10.00% (2025-01-31)" in after
    # 12:00 UTC = 07:00 ET (pre-market) on Fri 31 Jan: same-day session
    pre = E.attach_price_context(mk("2025-01-31 12:00"), closes)["Financial context"].iloc[0]
    assert "pre-market" in pre and "-10.00% (2025-01-31)" in pre
    # date only: both numbers shown and flagged
    dateonly = E.attach_price_context(mk("2025-01-30"), closes)["Financial context"].iloc[0]
    assert "release time unknown" in dateonly and "+1.00% (2025-01-30)" in dateonly and "-10.00% (2025-01-31)" in dateonly
    # Saturday release -> next trading session (Monday)
    sat = E.attach_price_context(mk("2025-02-01 15:00"), closes)["Financial context"].iloc[0]
    assert "(2025-02-03)" in sat


def test_sec_events_use_acceptance_time():
    sub = FX.fixture_sec_fetchers(["AAA"])["submissions"](1, None)
    ev = F.filings_to_events(sub, "AAA", 1)
    assert ev["Date"].iloc[0] == pd.Timestamp("2025-01-30 21:30", tz="UTC")
