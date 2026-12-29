import json
import numpy as np, pandas as pd, pytest
import bot, vwap
from strategies import Bars
from test_bot import CFG, fake

def bars(c, **k):
    c = np.array(c, float); i = [str(x.date()) for x in pd.bdate_range("2024-01-01", periods=len(c))]
    return Bars(pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * .99, "Close": c, "Volume": 100., "Dividends": 0., "Stock Splits": 0.}, index=i).assign(**k))

def play(b, pick=vwap.crossed):
    a = vwap.new()
    for d in b.idx: vwap.process(a, CFG, "KR", d, {"A": b, "069500": b}, ["A"], 1., pick=pick)
    return a

WAVE = [100.] * 40 + list(np.linspace(99, 80, 20)) + list(np.linspace(82, 130, 30)) + list(np.linspace(128, 105, 25))

def test_buys_next_open_and_sells_after_cross_down():
    b = bars(WAVE); a = play(b); t = a["trades"][0]; e, w = vwap.lines(b); i, j = b.pos[t["in"]], b.pos[t["out"]]
    assert e[i - 2] <= w[i - 2] and e[i - 1] > w[i - 1] and e[j - 1] < w[j - 1] and (e[i:j - 1] >= w[i:j - 1]).all()
    gross = b.o[j] / b.o[i] - 1; assert 0 < gross - t["pct"] / 100 < .01 and not a["positions"]
    assert a["cash"]["KR"] == pytest.approx(1e7 + sum(x["pnl"] for x in a["trades"]), abs=3)

def test_stop_is_20_percent_with_costs_and_split_is_kept():
    c = [100.] * 40 + [60.] * 3; a = play(bars(c), lambda b, i: i == 35); assert a["trades"][0]["pct"] < -39
    s = np.zeros(45); s[40] = 2; a = play(bars([100.] * 40 + [50.] * 5, **{"Stock Splits": s}), lambda b, i: i == 35)
    assert not [t for t in a["trades"] if t["pct"] < -2]
    low = np.full(45, 99.); low[40] = 70; c = bars([100.] * 45, Low=low); assert play(c, lambda b, i: i == 35)["trades"][0]["pct"] == pytest.approx(-20, abs=.1)

def test_past_does_not_depend_on_future():
    c = 100 * np.cumprod(1 + np.random.default_rng(4).normal(.0005, .02, 400)); assert play(bars(c[:300]))["equity"] == play(bars(c))["equity"][:300]

def minutes(paths):
    out = []
    for d, c in paths:
        i = pd.date_range(f"{d} 09:30", periods=len(c), freq="1min", tz="America/New_York"); out.append(pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 10.}, index=i))
    return pd.concat(out)

DAY = list(np.linspace(100, 97, 120)) + list(np.linspace(97, 104, 180)) + list(np.linspace(104, 102, 90))

def test_video_rules_on_three_minute_bars():
    m = minutes([("2026-01-05", [100.] * 390), ("2026-01-06", DAY)]); d = m.resample("3min", origin="start_day").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
    T = vwap.fast_day(d); assert T and all("09:30" < t[3] < t[4] <= "15:57" for t in T)
    up = [t for t in T if t[0] == 1][-1]; assert up[2] > up[1] and up[3] > "11:30"
    cut = d[d.index <= pd.Timestamp("2026-01-06 " + up[4], tz="America/New_York")]; assert vwap.fast_day(cut)[:len(T) - 1] == T[:len(T) - 1]

def test_fast_account_once_per_day_and_waits_when_a_symbol_is_missing():
    m = {s: minutes([("2026-01-05", [100.] * 390), ("2026-01-06", DAY), ("2026-01-07", DAY)]) for s in vwap.FAST_SYMS}; a = vwap.new(); f = a["fast"]
    vwap.fast_process(a, CFG, {**m, "SPY": None}, "2026-01-06"); assert not f["last"]
    vwap.fast_process(a, CFG, m, "2026-01-06"); n = len(f["trades"]); assert n and f["last"] == "2026-01-06" and f["cash"] != vwap.START
    vwap.fast_process(a, CFG, m, "2026-01-06"); assert len(f["trades"]) == n
    vwap.fast_process(a, CFG, m, "2026-01-07"); assert f["last"] == "2026-01-07" and len(f["equity"]) == 2
    assert all(t["pct"] < 0 for t in f["trades"] if t["in"] == t["out"])

def test_inside_bot_and_failure_is_isolated(fake, monkeypatch):
    monkeypatch.setattr("sys.argv", ["bot.py"]); bot.main(); v = json.loads((fake / "data.json").read_text()); s = json.loads((fake / "state.json").read_text())
    assert v["vwap"]["now"] == 20_000_000 and "영상 방법" in (fake / "report.md").read_text() and not [w for w in v["warnings"] if "영상" in w]
    (fake / "state.json").unlink(); monkeypatch.setattr(vwap, "process", lambda *a, **k: 1 / 0); bot.main()
    assert json.loads((fake / "state.json").read_text())["books"] == s["books"] and any("영상" in w for w in json.loads((fake / "data.json").read_text())["warnings"])
