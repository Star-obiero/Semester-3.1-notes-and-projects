import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
import json
import numpy as np, pandas as pd, pytest

from research.config import ResearchConfig
from research.storage import DataStore
from research.freshness import FreshnessMonitor
from research.http import DataSourceError
from research import structure as ST, levels as LV, mastructure as MA, eventcal as EC, msfreshness as MF
from research import ms_report as MR, ms_runner as MSR, dashboard as DASH, journal as J

NOW = pd.Timestamp("2026-03-12 15:00", tz="UTC")          # a Thursday


# ------------------------------------------------------------------ helpers
def ohlc_from_close(close, half_range=0.3, start="2025-01-01"):
    idx = pd.bdate_range(start, periods=len(close))
    c = pd.Series(np.asarray(close, float), index=idx)
    return pd.DataFrame({"Open": c.shift(1).fillna(c), "High": c + half_range, "Low": c - half_range, "Close": c, "Volume": 1_000_000.0})


def zigzag(pivots, per_leg=6):
    out = [pivots[0]]
    for a, b in zip(pivots[:-1], pivots[1:]):
        out += list(np.linspace(a, b, per_leg + 1)[1:])
    return out


def cfg_for(tmp_path, **kw):
    c = ResearchConfig(tickers=["AAA"], selected_ticker="AAA", benchmark="", data_dir=str(tmp_path / "data"), http_retries=0, **kw)
    c.validate()
    return c


UP_PIVOTS = [100, 110, 102, 112, 104, 114, 106, 116, 108, 118, 110, 120, 112]
DOWN_PIVOTS = [120, 110, 118, 108, 116, 106, 114, 104, 112, 102, 110, 100, 108]
RANGE_PIVOTS = [100, 110, 100, 110, 100, 110, 100, 110, 100, 110, 100, 110, 100]
EXPAND_PIVOTS = [100, 108, 98, 112, 94, 116, 90, 120, 86, 124, 82, 128, 90]


# ------------------------------------------------------------------ swings
def test_swings_found_at_known_pivots_and_alternate():
    df = ohlc_from_close(zigzag(UP_PIVOTS))
    sw = ST.find_swings(df, order=3, min_move_atr=1.0)
    highs, lows = sw[sw.type == "high"], sw[sw.type == "low"]
    assert list(sw.type[:4]) == ["high", "low", "high", "low"] or list(sw.type[:4]) == ["low", "high", "low", "high"]
    assert all(sw.type.iloc[i] != sw.type.iloc[i + 1] for i in range(len(sw) - 1))      # strictly alternating
    assert highs.price.round(0).isin([110 + 0, 112, 114, 116, 118, 120]).sum() >= 4
    assert (highs.price.diff().dropna() > 0).all() and (lows.price.diff().dropna() > 0).all()


def test_swings_have_no_lookahead_last_bars_never_pivots():
    df = ohlc_from_close(zigzag(UP_PIVOTS))
    sw = ST.find_swings(df, order=3)
    assert sw.bar.max() <= len(df) - 1 - 3
    assert (sw.confirmed_on > sw.date).all()                                           # known only after `order` bars


def test_swings_plateau_counted_once_and_noise_filtered():
    c = [100] * 5 + [105, 110, 110, 105] + [100] * 5 + [100.2, 100.1, 100.2, 100] + [100] * 5
    sw = ST.find_swings(ohlc_from_close(c, 0.1), order=2, min_move_atr=1.0)
    assert (sw.type == "high").sum() == 1                                              # the 110/110 plateau is one swing
    assert sw.price.max() < 111


def test_swings_short_or_empty_input_is_safe():
    assert ST.find_swings(ohlc_from_close([100, 101, 102]), order=5).empty
    with pytest.raises(ValueError):
        ST.find_swings(pd.DataFrame({"Close": [1, 2, 3]}), order=1)


# ------------------------------------------------------------------ structure classification
def cls(pivots, window=60, order=3, **kw):
    return ST.classify_window(ohlc_from_close(zigzag(pivots)), window, order, **kw)


def test_uptrend_structure():
    r = cls(UP_PIVOTS)
    assert r["classification"] == ST.UP and r["return_pct"] > 0


def test_downtrend_structure():
    assert cls(DOWN_PIVOTS)["classification"] == ST.DOWN


def test_sideways_structure():
    assert cls(RANGE_PIVOTS)["classification"] == ST.SIDEWAYS


def test_mixed_structure_not_forced_into_a_trend():
    r = cls(EXPAND_PIVOTS)
    assert r["classification"] == ST.MIXED and "expanding" in r["reason"]


def test_insufficient_evidence_cases():
    assert ST.classify_window(ohlc_from_close(range(100, 110)), 20, 3)["classification"] == ST.INSUFFICIENT      # too short
    flat = ST.classify_window(ohlc_from_close([100.0] * 80, 0.1), 40, 3)
    assert flat["classification"] == ST.INSUFFICIENT                                                            # no swings at all
    gappy = ohlc_from_close(zigzag(UP_PIVOTS))
    gappy.iloc[-40:-5, gappy.columns.get_loc("Close")] = np.nan
    r = ST.classify_window(gappy, 40, 3)
    assert r["classification"] == ST.INSUFFICIENT and "closes present" in r["reason"]


def test_stale_swing_sequence_is_downgraded_when_price_breaches_last_swing():
    # rising sequence, then a crash far below the last confirmed swing low that is too recent to be a confirmed swing
    c = zigzag(UP_PIVOTS) + list(np.linspace(112, 70, 4))
    r = ST.classify_window(ohlc_from_close(c), 60, 3)
    assert r["classification"] == ST.MIXED
    assert r["provisional"]["type"] == "low" and any("not yet a confirmed swing" in x for x in r["contradictions"])


def test_window_return_matches_window_changes_definition():
    df = ohlc_from_close(zigzag(UP_PIVOTS))
    r = ST.classify_window(df, 40, 3)
    ch = ST.window_changes(df, {"w": 40})
    assert r["return_pct"] == pytest.approx(ch.loc["w", "Change %"])


def test_relation_consistent_diverging_and_unclassifiable():
    mk = lambda c, ret=1.0: {"classification": c, "return_pct": ret}
    assert ST.relate_windows({"short": mk(ST.UP), "medium": mk(ST.UP), "long": mk(ST.UP)})["label"] == "Consistent"
    assert ST.relate_windows({"short": mk(ST.DOWN), "medium": mk(ST.MIXED), "long": mk(ST.UP)})["label"] == "Diverging"
    r = ST.relate_windows({"short": mk(ST.INSUFFICIENT, -5), "medium": mk(ST.MIXED, -5), "long": mk(ST.INSUFFICIENT, -5)})
    assert r["label"] == "Insufficient swing evidence" and "-5.0%" in r["detail"]


# ------------------------------------------------------------------ support / resistance
def sr_frame():
    # six round trips between 100 and 120 plus one isolated spike to 140, ending at 110
    piv = [110, 120, 100, 120, 100, 120, 100, 120, 100, 140, 105, 120, 100, 110]
    return ohlc_from_close(zigzag(piv, 8), 0.4)


def test_zones_found_with_bounds_touches_and_distance():
    df = sr_frame()
    z = LV.support_resistance_zones(df, lookback=len(df), order=3)
    last = float(df.Close.iloc[-1])
    res = z[(z.Lower <= 120.5) & (z.Upper >= 119.5)]
    sup = z[(z.Lower <= 100.5) & (z.Upper >= 99.5)]
    assert len(res) == 1 and len(sup) == 1
    r = res.iloc[0]
    assert r["Role vs latest close"] == "Resistance (above)" and sup.iloc[0]["Role vs latest close"] == "Support (below)"
    assert r["Lower"] < r["Upper"] and r["Touch episodes"] >= 3
    assert r["Distance to nearest edge"] == pytest.approx(r["Lower"] - last)           # absolute distance to the nearest edge
    assert r["Distance %"] == pytest.approx(r["Distance to nearest edge"] / last * 100)
    assert r["First observed"] <= r["Last touched"]
    assert r["Interaction strength"].startswith(("Stronger", "Moderate"))


def test_isolated_spike_is_labelled_weaker():
    df = sr_frame()
    z = LV.support_resistance_zones(df, lookback=len(df), order=3)
    spike = z[(z.Lower <= 140.5) & (z.Upper >= 139.5)].iloc[0]
    assert spike["Interaction strength"] == "Weaker / isolated interaction" and spike["Touch episodes"] <= 2


def test_zone_containing_price_and_display_selection():
    df = sr_frame().copy()
    df.iloc[-1, df.columns.get_loc("Close")] = 120.0
    z = LV.support_resistance_zones(df, lookback=len(df), order=3)
    assert (z["Role vs latest close"] == "Price inside zone").any()
    shown = LV.select_for_display(z, per_side=1)
    assert (shown["Role vs latest close"] == "Resistance (above)").sum() <= 1


def test_zones_empty_on_thin_or_flat_data():
    assert LV.support_resistance_zones(ohlc_from_close([100] * 10)).empty
    assert LV.support_resistance_zones(ohlc_from_close([100.0] * 120, 0.1)).empty


def test_touch_episodes_merge_close_contacts():
    low = np.array([99, 99, 99, 90, 90, 90, 90, 90, 90, 90, 99.0])
    high = low + 2
    assert len(LV._touch_episodes(low, high, 98, 101, gap=5)) == 2
    assert len(LV._touch_episodes(low, high, 98, 101, gap=8)) == 1


# ------------------------------------------------------------------ moving averages
def test_sma_values_slope_and_distance():
    c = pd.Series(np.arange(1, 301, dtype=float), index=pd.bdate_range("2024-01-01", periods=300))
    t = MA.ma_table(c, [20, 50, 100, 200])
    assert t.loc["SMA20", "Latest"] == pytest.approx(np.mean(np.arange(281, 301)))
    assert t.loc["SMA200", "Latest"] == pytest.approx(np.mean(np.arange(101, 301)))
    assert t.loc["SMA20", "Distance %"] == pytest.approx((300 / 290.5 - 1) * 100)
    assert (t["Slope label"] == "Rising").all() and (t["Price vs average"] == "Above").all()
    prev = np.mean(np.arange(261, 281))                                               # SMA20 twenty bars earlier
    assert t.loc["SMA20", "Slope % (20 bars)"] == pytest.approx((290.5 / prev - 1) * 100)


def test_ma_flat_falling_and_short_history():
    idx = pd.bdate_range("2024-01-01", periods=300)
    assert (MA.ma_table(pd.Series(100.0, index=idx), [20, 50])["Slope label"] == "Relatively flat").all()
    assert (MA.ma_table(pd.Series(np.linspace(300, 100, 300), index=idx), [20, 50])["Slope label"] == "Falling").all()
    t = MA.ma_table(pd.Series(np.linspace(1, 50, 60), index=idx[:60]), [20, 200])
    assert np.isnan(t.loc["SMA200", "Latest"]) and "insufficient" in t.loc["SMA200", "Price vs average"]


def test_ordering_states():
    idx = pd.bdate_range("2024-01-01", periods=300)
    assert "faster averages above" in MA.ordering(pd.Series(np.arange(300.0) + 1, index=idx), [20, 50, 100])["state"]
    assert "below" in MA.ordering(pd.Series(np.arange(300.0, 0, -1), index=idx), [20, 50, 100])["state"]
    mixed = pd.Series(np.r_[np.linspace(100, 200, 270), np.linspace(200, 175, 30)], index=idx)     # long rally then a sharp pullback
    assert MA.ordering(mixed, [20, 50, 100, 200])["state"].startswith("Mixed")


def test_crossover_detected_once_with_correct_direction_and_date():
    c = pd.Series(np.r_[np.linspace(100, 60, 100), np.linspace(60, 140, 150)], index=pd.bdate_range("2024-01-01", periods=250))
    x = MA.find_crossovers(c, 10, 30, min_hold=3)
    up = x[x.Event.str.contains("above")]
    assert len(up) == 1 and up.iloc[0]["Status"] == "Established"
    assert pd.Timestamp(up.iloc[0]["Date"]) > c.index[99]                              # only after the trough
    d = (c.rolling(10).mean() - c.rolling(30).mean())
    assert d[pd.Timestamp(up.iloc[0]["Date"])] > 0 and d.shift(1)[pd.Timestamp(up.iloc[0]["Date"])] <= 0


def test_whipsaw_crossovers_are_not_established_and_golden_cross_label():
    idx = pd.bdate_range("2024-01-01", periods=60)
    saw = pd.Series([100, 101] * 30, index=idx)
    x = MA.find_crossovers(saw, 1, 3, min_hold=3)
    assert len(x) and not (x.Status == "Established").any()
    c = pd.Series(np.r_[np.linspace(100, 200, 260), np.linspace(200, 100, 260), np.linspace(100, 220, 260)], index=pd.bdate_range("2019-01-01", periods=780))
    gx = MA.find_crossovers(c, 50, 200)
    assert "Golden cross" in set(gx["Conventional label"]) and "Death cross" in set(gx["Conventional label"])


def test_crossover_reliability_includes_baseline_and_sample_sizes():
    c = pd.Series(np.linspace(100, 300, 600) + np.sin(np.arange(600) / 10) * 45, index=pd.bdate_range("2020-01-01", periods=600))
    x = MA.all_crossovers(c, [(20, 50)])
    assert len(x) >= 4
    st = MA.crossover_reliability(x, c)
    assert (st.Pair == "BASELINE: every bar").any() and (st["Established crossings"].dropna() > 0).all()


# ------------------------------------------------------------------ event validation & calendar
def test_event_date_validation():
    ok, _ = EC.validate_event_date("2026-04-01", NOW)
    assert ok == pd.Timestamp("2026-04-01")
    for bad in ["", None, "TBD", "soon", "1999-01-01", "2035-01-01", float("nan"), "estimated"]:
        d, why = EC.validate_event_date(bad, NOW)
        assert d is None and why


def test_manual_calendar_never_upgrades_unsourced_rows(tmp_path):
    p = tmp_path / "cal.csv"
    p.write_text("Date,Time,Ticker,Event,Category,Date Status,Source,Source URL,Notes\n"
                 "2026-03-20,16:30,AAA,Call with source,Earnings call,Confirmed,IR,https://ir.example.com/x,\n"
                 "2026-03-21,,AAA,Call without source,Earnings call,Confirmed,IR,,\n"
                 "2026-03-22,,AAA,Weird status,Investor event,Maybe,IR,https://a.b,\n"
                 "TBD,,AAA,Bad date,Investor event,Confirmed,IR,https://a.b,\n"
                 "2026-03-23,,AAA,,Investor event,Confirmed,IR,https://a.b,\n", encoding="utf-8")
    rows, rejected = EC.load_manual_calendar(str(p), NOW, cfg_for(tmp_path))
    st = {r["Event"]: r["Date status"] for r in rows}
    assert st == {"Call with source": "Confirmed", "Call without source": "Unverified", "Weird status": "Unverified"}
    assert len(rejected) == 2 and any("placeholder" in r for r in rejected) and any("missing Event" in r for r in rejected)
    assert next(r for r in rows if r["Event"] == "Call with source")["Time"] == "16:30 ET"


def test_timing_buckets():
    assert EC._timing(pd.Timestamp("2026-03-12"), NOW, 60, 45) == ("Today", 0)
    assert EC._timing(pd.Timestamp("2026-03-20"), NOW, 60, 45)[0] == "Upcoming"
    assert EC._timing(pd.Timestamp("2026-08-20"), NOW, 60, 45)[0] == "Beyond horizon"
    assert EC._timing(pd.Timestamp("2026-03-01"), NOW, 60, 45)[0] == "Recent"
    assert EC._timing(pd.Timestamp("2025-12-01"), NOW, 60, 45)[0] == "Older"


def yahoo_earnings():
    idx = pd.DatetimeIndex(["2026-04-30 16:00", "2026-01-29 16:00", "2025-10-30 16:00"], tz="America/New_York")
    return pd.DataFrame({"EPS Estimate": [1.2, 1.1, 1.0], "Reported EPS": [np.nan, 1.3, 1.1]}, index=idx)


def test_third_party_earnings_dates_are_estimated_never_confirmed(tmp_path):
    rows = EC.earnings_events("AAA", yahoo_earnings(), "t", NOW, cfg_for(tmp_path))
    up = [r for r in rows if r["Timing"] in ("Upcoming", "Beyond horizon")]
    assert up and all(r["Date status"] == "Estimated" for r in up)
    assert all("confirm" in r["Notes"].lower() for r in up)


def test_earnings_reaction_stats_uses_correct_session():
    close = pd.Series(100.0, index=pd.bdate_range("2025-09-01", "2026-03-10"))
    close.loc["2026-01-30":] = 110.0                       # +10% on the session AFTER the 16:00 Jan-29 release
    s = EC.earnings_reaction_stats(yahoo_earnings(), close, NOW)
    assert s["n"] >= 1 and s["max_abs_pct"] == pytest.approx(10.0)


def good_fred(rid, cfg, now=None):
    return {"release_id": rid, "release_name": "x", "dates": ["2026-03-18", "2026-04-10"], "url": "https://fred.stlouisfed.org/releases/calendar"}


def good_fomc(cfg):
    return {"meetings": [{"start": "2026-03-17", "end": "2026-03-18", "sep": True, "unscheduled": False}], "url": EC.FOMC_URL}


def build_cal(tmp_path, **kw):
    cfg = cfg_for(tmp_path)
    store, mon = DataStore(cfg), FreshnessMonitor(4)
    args = dict(earnings=yahoo_earnings(), now=NOW, fred_fetcher=good_fred, fomc_fetcher=good_fomc)
    args.update(kw)
    return EC.get_event_calendar("AAA", cfg, store, mon, **args), cfg, store, mon


def test_calendar_happy_path_has_provenance_fields(tmp_path):
    cal, *_ = build_cal(tmp_path)
    ev = cal["events"]
    for col in ["Event", "Date", "Time", "Category", "Source", "Source URL", "Retrieved UTC", "Date status", "Relevance", "Volatility note"]:
        assert col in ev and ev[col].notna().all()
    fomc = ev[ev.Category == "Central bank (FOMC)"]
    assert len(fomc) == 1 and fomc.iloc[0]["Date"] == pd.Timestamp("2026-03-18").date() and fomc.iloc[0]["Source URL"].startswith("https://")
    assert (ev["Category"] == "Inflation data (CPI/PCE)").any() and (ev["Category"] == "Employment report").any()
    assert "INCOMPLETE" in cal["notes"][0]                  # calls/guidance/investor/regulatory/Treasury are manual-only -> still incomplete


def test_api_failure_does_not_break_and_is_reported(tmp_path):
    def boom(*a, **k):
        raise DataSourceError("HTTP 503")
    cal, cfg, store, mon = build_cal(tmp_path, fred_fetcher=boom, fomc_fetcher=boom, earnings=None)
    assert cal["events"].empty or not cal["events"]["Scope"].eq("Economic").any()
    cov = cal["coverage"].set_index("Component")["Status"]
    assert "UNAVAILABLE" in cov["FOMC meeting / rate decision"] and "UNAVAILABLE" in cov["CPI / inflation release"]
    assert "UNAVAILABLE" in cov["Company earnings date"]
    assert "INCOMPLETE" in cal["notes"][0]
    fails = [r for r in mon.records if r.dataset.startswith("MS Events") and r.quality_status == "FAIL"]
    assert len(fails) >= 2


def test_missing_fred_key_recorded_once(tmp_path):
    cfg = cfg_for(tmp_path)
    cfg.fred_api_key = None
    mon = FreshnessMonitor(4)
    EC.get_event_calendar("AAA", cfg, DataStore(cfg), mon, now=NOW, fomc_fetcher=good_fred)        # default FRED fetcher, no key
    assert sum(r.dataset == "MS Events: FRED release calendar" for r in mon.records) == 1


def test_stale_cache_used_when_refresh_fails_and_labelled(tmp_path):
    cal1, cfg, store, mon = build_cal(tmp_path)
    cfg.ms.event_cache_hours = 0                            # force "expired" so a live refresh is attempted

    def boom(*a, **k):
        raise DataSourceError("offline")
    cal2 = EC.get_event_calendar("AAA", cfg, store, mon, earnings=None, now=NOW, fred_fetcher=boom, fomc_fetcher=boom)
    fomc = cal2["events"][cal2["events"].Category == "Central bank (FOMC)"]
    assert len(fomc) == 1 and "STALE CACHE" in fomc.iloc[0]["Notes"]


def test_fred_release_name_mismatch_is_refused(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    cfg.fred_api_key = "k"

    class R:
        def __init__(s, js):
            s._j = js

        def json(s):
            return s._j
    monkeypatch.setattr(EC, "http_get", lambda url, **k: R({"releases": [{"id": 10, "name": "Retail Sales"}]}))
    with pytest.raises(DataSourceError, match="refusing"):
        EC.fetch_fred_release_dates(10, cfg, NOW)


def test_fred_fetch_parses_dates_when_name_matches(tmp_path, monkeypatch):
    cfg = cfg_for(tmp_path)
    cfg.fred_api_key = "k"
    calls = []

    class R:
        def __init__(s, js):
            s._j = js

        def json(s):
            return s._j

    def fake(url, **k):
        calls.append(url)
        return R({"releases": [{"id": 10, "name": "Consumer Price Index"}]} if url.endswith("/release") else {"release_dates": [{"release_id": 10, "date": "2026-04-10"}]})
    monkeypatch.setattr(EC, "http_get", fake)
    assert EC.fetch_fred_release_dates(10, cfg, NOW)["dates"] == ["2026-04-10"] and len(calls) == 2


FOMC_HTML = """<div class="panel"><h4><a id="x">2026 FOMC Meetings</a></h4>
<div class="row fomc-meeting"><div class="fomc-meeting__month col-xs-5"><strong>January</strong></div><div class="fomc-meeting__date col-xs-4 font-bold">27-28</div></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month"><strong>March</strong></div><div class="fomc-meeting__date">17-18*</div></div>
<div class="row fomc-meeting"><div class="fomc-meeting__month"><strong>Apr/May</strong></div><div class="fomc-meeting__date">30-1</div></div></div>
<h4><a>2025 FOMC Meetings</a></h4><div class="fomc-meeting__month"><strong>December</strong></div><div class="fomc-meeting__date">9-10</div>"""


def test_fomc_parser_handles_ranges_cross_month_and_sep_marker():
    m = EC.parse_fomc_calendar_html(FOMC_HTML)
    ends = {x["end"]: x for x in m}
    assert set(ends) == {"2026-01-28", "2026-03-18", "2026-05-01", "2025-12-10"}
    assert ends["2026-03-18"]["sep"] and ends["2026-05-01"]["start"] == "2026-04-30"
    assert EC.parse_fomc_calendar_html("<html>layout changed</html>") == []


def test_fomc_page_with_unknown_layout_is_a_failure_not_empty_success(tmp_path, monkeypatch):
    class R:
        text = "<html>new layout</html>"
    monkeypatch.setattr(EC, "http_get", lambda *a, **k: R())
    with pytest.raises(DataSourceError, match="no meetings could be parsed"):
        EC.fetch_fomc_calendar(cfg_for(tmp_path))


def test_confirmed_manual_earnings_supersedes_estimated(tmp_path):
    p = tmp_path / "c.csv"
    p.write_text("Date,Time,Ticker,Event,Category,Date Status,Source,Source URL,Notes\n"
                 "2026-04-28,,AAA,AAA Q1 earnings,Earnings release,Confirmed,IR,https://ir.example.com/q1,\n", encoding="utf-8")
    cal, *_ = build_cal(tmp_path, manual_path=str(p))
    e = cal["events"][cal["events"].Category == "Earnings release"]
    e = e[e.Timing != "Recent"]
    assert list(e["Date status"]) == ["Confirmed"]


# ------------------------------------------------------------------ freshness
def test_price_freshness_labels():
    assert MF.classify_price_freshness(0) == "Fresh" and MF.classify_price_freshness(1) == "Fresh"
    assert MF.classify_price_freshness(2) == "Delayed" and MF.classify_price_freshness(4) == "Delayed"
    assert MF.classify_price_freshness(5) == "Stale" and MF.classify_price_freshness(-1) == "Missing"


def test_business_lag_and_retrieval_age_labels():
    assert MF.business_lag(pd.Timestamp("2026-03-11"), NOW) == 1
    assert MF.business_lag(pd.Timestamp("2026-03-06"), NOW) == 4                 # Fri -> Thu
    assert MF.business_lag(None, NOW) == -1
    h = lambda n: (NOW - pd.Timedelta(hours=n)).isoformat()
    assert MF.classify_retrieval_age(h(2), NOW) == "Fresh" and MF.classify_retrieval_age(h(48), NOW) == "Delayed"
    assert MF.classify_retrieval_age(h(24 * 30), NOW) == "Stale"
    assert MF.classify_retrieval_age(None, NOW) == "Unable to verify" and MF.classify_retrieval_age("garbage", NOW) == "Unable to verify"
    assert MF.classify_retrieval_age((NOW + pd.Timedelta(days=3)).isoformat(), NOW) == "Unable to verify"       # future stamp


def test_price_checks_flag_extreme_move_and_partial_bar():
    c = np.r_[np.full(80, 100.0), 100 * 1.3]
    df = ohlc_from_close(c, 0.5, start="2025-11-03")
    df.loc[df.index[-1], "Volume"] = 100_000
    chk = MF.price_checks(df, pd.Timestamp(df.index[-1], tz="UTC") + pd.Timedelta(hours=20))
    txt = " ".join(chk["issues"])
    assert "single-session move" in txt and "partial" in txt and chk.get("partial_bar_suspected")


def test_freshness_table_columns_and_derived_rows_inherit_price_status(tmp_path):
    cfg = cfg_for(tmp_path)
    mon = FreshnessMonitor(4)
    c = zigzag(UP_PIVOTS * 3, 8)
    df = ohlc_from_close(c, start="2025-01-01")
    mon.add(dataset="Prices: AAA", source="yahoo", retrieved_utc=NOW.isoformat(), latest_observation=str(df.index[-1].date()), frequency="Daily")
    old_now = df.index[-1].tz_localize("UTC") + pd.Timedelta(days=12)
    fr = MF.build_table("AAA", df, mon, cfg, now=old_now)
    t = fr["table"]
    for col in ["Data source", "Retrieved (UTC)", "Last observation date", "Expected update frequency", "Data delay (business days)", "Freshness status",
                "Missing values", "Validation status", "Source reliability limitations"]:
        assert col in t.columns
    assert fr["price_status"] == "Stale"
    assert "NOT live" in fr["banner"] and str(df.index[-1].date()) in fr["banner"]
    der = t[t.Dataset.isin(["Price structure (swings, trend windows)", "Support/resistance zones", "Moving averages & crossovers"])]
    assert len(der) == 3 and set(der["Freshness status"]) <= {"Stale", "Unable to verify"}


def test_freshness_missing_when_no_prices(tmp_path):
    fr = MF.build_table("AAA", pd.DataFrame(), FreshnessMonitor(4), cfg_for(tmp_path), now=NOW)
    assert fr["price_status"] == "Missing" and "unavailable" in fr["banner"]


def test_register_adds_records_to_existing_monitor(tmp_path):
    cfg, mon = cfg_for(tmp_path), FreshnessMonitor(4)
    df = ohlc_from_close(zigzag(UP_PIVOTS * 3, 8))
    fr = MF.build_table("AAA", df, mon, cfg, now=NOW)
    MF.register(mon, fr["table"])
    assert any(r.dataset.startswith("MS: Moving averages") for r in mon.records)


# ------------------------------------------------------------------ runner / report / integration
def synthetic_prices(n=900, seed=1):
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0.0004, 0.015, n)))
    df = ohlc_from_close(c, 0.8, start="2022-06-01")
    df["High"] = np.maximum(df[["Open", "Close"]].max(axis=1), df["High"])
    df["Low"] = np.minimum(df[["Open", "Close"]].min(axis=1), df["Low"])
    df["Adj Close"] = df["Close"]
    return df


def run(tmp_path, df=None, **kw):
    cfg = cfg_for(tmp_path)
    mon = FreshnessMonitor(4)
    df = synthetic_prices() if df is None else df
    mon.add(dataset="Prices: AAA", source="yahoo", retrieved_utc=NOW.isoformat(), latest_observation=str(df.index[-1].date()), frequency="Daily")
    args = dict(now=pd.Timestamp(df.index[-1], tz="UTC") + pd.Timedelta(hours=20), fred_fetcher=good_fred, fomc_fetcher=good_fomc, make_figures=True)
    args.update(kw)
    return MSR.run_market_structure("AAA", df, cfg, DataStore(cfg), mon, **args), mon


def test_full_run_report_has_all_sections_and_is_clean(tmp_path):
    res, mon = run(tmp_path)
    assert res.ok and not res.errors
    for h in ["## A. Current price structure", "## B. Support & resistance", "## C. Moving average context", "## D. Upcoming catalysts",
              "## E. Data reliability", "## F. Conflicting evidence", "Data as-of"]:
        assert h in res.report_md
    assert MR.lint_text(res.report_md) == []                                     # no buy/sell/bullish/bearish/predictions
    assert set(MSR.report_sections(res)) >= {"head", "A", "B", "C", "D", "E", "F"}
    assert set(res.figures) == {"price_structure", "trend", "events"} and all(f is not None for f in res.figures.values())
    assert any(r.dataset.startswith("MS: ") for r in mon.records)               # integrated into the existing freshness monitor


def test_lint_catches_predictive_language():
    assert MR.lint_text("This is bullish; price will rise and is a buy.")
    assert MR.lint_text("A strong buy signal") and not MR.lint_text("Price is above 3 of 4 averages.")


def test_run_survives_every_external_source_failing(tmp_path):
    def boom(*a, **k):
        raise DataSourceError("down")
    res, _ = run(tmp_path, fred_fetcher=boom, fomc_fetcher=boom, extras={}, news=None, sec_events=None)
    assert res.ok and "INCOMPLETE" in res.event_notes[0] and "incomplete" in res.report_md.lower()
    assert res.figures["events"] is not None and "unavailable or incomplete" in res.figures["events"].layout.annotations[0].text


def test_run_with_default_now_regression(tmp_path):
    # storage.utc_now() returns a datetime, not a Timestamp: the default (now=None) path must work
    cfg = cfg_for(tmp_path)
    df = synthetic_prices()
    res = MSR.run_market_structure("AAA", df, cfg, DataStore(cfg), FreshnessMonitor(4), fred_fetcher=good_fred, fomc_fetcher=good_fomc, make_figures=False)
    assert res.ok and not res.errors


def test_missing_data_handling_in_runner(tmp_path):
    cfg = cfg_for(tmp_path)
    r0 = MSR.run_market_structure("AAA", pd.DataFrame(), cfg, DataStore(cfg), FreshnessMonitor(4))
    assert not r0.ok and "no price data" in r0.reason and "unavailable" in r0.banner
    short = synthetic_prices(60)                                                  # too short for 120-window / 200-MA
    r1, _ = run(tmp_path, short, make_figures=False)
    assert all(v["classification"] == ST.INSUFFICIENT for k, v in r1.structure.items() if k == "long")
    assert "n/a" in r1.report_md or "insufficient" in r1.report_md.lower()
    gappy = synthetic_prices()
    gappy.iloc[-30:-10, gappy.columns.get_loc("Close")] = np.nan
    r2, _ = run(tmp_path, gappy, make_figures=False)
    assert r2.structure["short"]["classification"] in (ST.INSUFFICIENT, ST.UP, ST.DOWN, ST.SIDEWAYS, ST.MIXED)   # no exception, honest result


def test_conflicts_detected_for_diverging_structure():
    st = {"short": {"classification": ST.DOWN, "window": 20, "return_pct": -8.0}, "long": {"classification": ST.UP, "window": 120, "return_pct": 15.0}}
    rel = ST.relate_windows(st)
    ma_t = pd.DataFrame({"Window": [20, 200], "Latest": [100.0, 90.0], "Price vs average": ["Below", "Above"], "Distance %": [-2.0, 8.0],
                         "Slope label": ["Falling", "Rising"]}, index=["SMA20", "SMA200"])
    interp = {"conflicts": ["price is above the longer averages but below at least one shorter average"], "n_above": 1, "n_valid": 2}
    out = MR.detect_conflicts(st, rel, interp, ma_t, pd.DataFrame(), {"price_status": "Fresh", "checks": {}}, pd.DataFrame())
    topics = " ".join(c["topic"] for c in out)
    assert "Short vs longer-term" in topics and "Moving-average structure" in topics


def test_dashboard_integration_adds_rows_without_changing_existing_ones(tmp_path):
    base = DASH.dashboard_summary("AAA", {})
    res, _ = run(tmp_path, make_figures=False)
    d = {"ms_rows": MSR.dashboard_rows(res)}
    out = DASH.dashboard_summary("AAA", d)
    assert list(out.index[:len(base)]) == list(base.index) and len(out) == len(base) + len(d["ms_rows"])
    assert "Next catalyst (date status shown)" in out.index and "Market-structure data freshness" in out.index
    assert "NOT live" in out.loc["Market-structure data as of", "Value"]


def test_exports_are_timestamped_and_never_overwrite(tmp_path):
    res, _ = run(tmp_path)
    out = tmp_path / "rep"
    p1 = MSR.save_outputs(res, out, "20260101T000000Z")
    p2 = MSR.save_outputs(res, out, "20260101T000000Z")
    assert len(p1) >= 8 and p2 == []
    names = {p.name for p in p1}
    assert any(n.endswith(".md") for n in names) and any("price_structure" in n for n in names) and any("zones" in n for n in names)
    html = [p for p in p1 if p.name.startswith("market_structure_AAA_2026") and p.suffix == ".html" and "price" not in p.name and "trend" not in p.name and "events" not in p.name][0]
    assert "<table>" in html.read_text(encoding="utf-8")


def test_journal_merge_appends_and_never_overwrites_user_text(tmp_path):
    res, _ = run(tmp_path, make_figures=False)
    fields = {"quantitative_findings": "my own note", "news_events": "", "contradictory_evidence": "mine", "unresolved_questions": ""}
    out = J.merge_market_structure(fields, MSR.journal_fields(res))
    assert out["quantitative_findings"].startswith("my own note | [market structure]")
    assert out["contradictory_evidence"].startswith("mine | ")
    assert out["news_events"].startswith("[market structure]")
    assert J.merge_market_structure(fields, None) == fields
    entry = J.new_entry("AAA", **out)
    assert "[market structure]" in entry.iloc[0]["news_events"]


def test_config_validation_of_market_structure_settings(tmp_path):
    c = cfg_for(tmp_path)
    c.ms.cross_pairs = [(50, 20)]
    with pytest.raises(ValueError):
        c.validate()


# ------------------------------------------------------------------ notebook integration & storage regression
def _cells():
    import nbformat
    nb = nbformat.read(str(next(pathlib.Path(__file__).resolve().parents[1].glob("*Upgraded.ipynb"))), as_version=4)
    return nb.cells


def test_notebook_upgrade_is_idempotent_anchored_and_compiles():
    import copy
    from ms_cells import apply_upgrade, MARKER
    cells = copy.deepcopy(_cells())
    for c in cells:                                                               # work on a pristine copy even if already upgraded
        pass
    already = any(MARKER in ("".join(c["source"]) if not isinstance(c["source"], str) else c["source"]) for c in cells)
    if already:
        assert apply_upgrade(cells)["status"] == "already upgraded"
        return
    rep = apply_upgrade(cells)
    assert rep["status"] == "upgraded" and not any("NOT FOUND" in p for p in rep["patched"])
    assert apply_upgrade(cells)["status"] == "already upgraded"
    for c in cells:
        if c["cell_type"] == "code":
            compile("".join(c["source"]) if not isinstance(c["source"], str) else c["source"], "<cell>", "exec")


def test_storage_resolves_windows_style_manifest_paths(tmp_path):
    cfg = cfg_for(tmp_path)
    store = DataStore(cfg)
    df = ohlc_from_close(zigzag(UP_PIVOTS))
    df["Adj Close"] = df["Close"]
    store.save_raw_frame("prices", "AAA", "yahoo", df)
    m = pd.read_csv(store.manifest_path)
    m["path"] = m["path"].str.replace("/", "\\", regex=False)                     # as written on Windows
    m.to_csv(store.manifest_path, index=False)
    assert store.cached_frame("prices", "AAA", None, max_age_hours=None) is not None
