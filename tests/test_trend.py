import json
import numpy as np, pandas as pd, pytest
import bot, trend
from strategies import Bars
from test_bot import CFG, fake

def etf(c, start="2024-01-01", **k):
    c = np.array(c, float); i = [str(x.date()) for x in pd.bdate_range(start, periods=len(c))]
    return Bars(pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1., "Dividends": 0., "Stock Splits": 0.}, index=i).assign(**k))

def play(b, first=0, live=True):
    a = trend.new()
    for d in b.idx[first:]: trend.process(a, CFG, "KR", d, {"069500": b}, 1., live)
    return a

def test_signal_has_a_gap_and_needs_200_days():
    base = [100.] * 199
    assert trend.signal(base + [101], False) and not trend.signal(base + [96], True)
    assert trend.signal(base + [98], True) and not trend.signal(base + [98], False) and not trend.signal([1, 2, 3], False)

def test_buys_and_sells_next_open_after_week_end():
    b = etf([100] * 210 + [110] * 20 + [80] * 20); a = play(b); buy, sell = a["log"]; day = lambda t: pd.Timestamp(t).dayofweek
    assert day(buy["t"]) == day(sell["t"]) == 0 and buy["t"] > b.idx[210] and sell["t"] > b.idx[230] and [buy["price"], sell["price"]] == [110, 80]
    m = a["m"]["KR"]; assert m["qty"] == 0 and m["now"] == pytest.approx(1e7 * 80 / 110, rel=.003) and m["now"] < 1e7 * 80 / 110

def test_past_does_not_depend_on_future():
    c = 100 * np.cumprod(1 + np.random.default_rng(4).normal(.0004, .012, 600)); full = play(etf(c))["equity"]
    assert play(etf(c[:450]))["equity"] == full[:450] and len({x[1] for x in full}) > 50

def test_starts_only_above_line_and_keeps_split_and_dividend():
    assert not play(etf([100] * 219 + [90, 90, 90]), 219)["log"]
    s, d = np.zeros(230), np.zeros(230); s[225], d[227] = 2, 1
    a = play(etf([100] * 219 + [110] * 6 + [55] * 5, **{"Stock Splits": s, "Dividends": d}), 219); m = a["m"]["KR"]
    assert m["qty"] * 55 == pytest.approx(1e7, rel=.002) and m["cash"] == pytest.approx(m["qty"] * (1 - CFG["비용"]["국내_배당세"]))

def test_inside_bot_and_failure_is_isolated(fake, monkeypatch):
    monkeypatch.setattr("sys.argv", ["bot.py"]); bot.main(); v = json.loads((fake / "data.json").read_text()); s = json.loads((fake / "state.json").read_text())
    assert v["trend"]["now"] == 20_000_000 and v["trend"]["days"] and "지수 추세 계좌" in (fake / "report.md").read_text() and not [w for w in v["warnings"] if "지수 추세" in w]
    (fake / "state.json").unlink(); monkeypatch.setattr(trend, "process", lambda *a: 1 / 0); bot.main()
    assert json.loads((fake / "state.json").read_text())["books"] == s["books"] and any("지수 추세" in w for w in json.loads((fake / "data.json").read_text())["warnings"])
