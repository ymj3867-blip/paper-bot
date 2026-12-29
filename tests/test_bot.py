import copy, json, sys, zlib
from pathlib import Path
import numpy as np, pandas as pd, pytest
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
import bot, engine
from strategies import Bars, hoffman_setup, jeafx_zone, trendline_broken

CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

def free():
    c = copy.deepcopy(CFG); c["비용"] = dict.fromkeys(c["비용"], 0); return c

def frame(rows, start="2025-01-01"):
    idx = pd.bdate_range(start, periods=len(rows)).strftime("%Y-%m-%d")
    return pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], index=idx).assign(Volume=1e6)

def walk(seed, n=700, p0=100, start="2024-01-01"):
    r = np.random.default_rng(seed); c = p0 * np.exp(np.cumsum(r.normal(.0006, .015, n)))
    o = np.r_[p0, c[:-1]] * np.exp(r.normal(0, .004, n))
    h = np.maximum(o, c) * (1 + abs(r.normal(0, .006, n))); l = np.minimum(o, c) * (1 - abs(r.normal(0, .006, n)))
    d = frame(np.c_[o, h, l, c], start); d["Volume"] = r.integers(1e5, 1e7, n).astype(float)
    d["Dividends"] = 0.0; d["Stock Splits"] = 0.0; return d

def test_netflix_example_from_video():
    """영상 예시: 97.63 매수, 94.80 손절, 103.29 절반, 118.40 나머지 = +13.5%"""
    c, b = free(), engine.new_book(CFG)
    p = engine.open_position(b, c, "US", "NFLX", 97.63, 94.80, "d", 1400, 2e7, 2, "half")
    assert p["target"] == pytest.approx(103.29)
    engine.manage_bar(b, c, p, 100, 104, 99, "d", 1400)
    assert p["half"] and p["stop"] == pytest.approx(97.63)
    engine.sell(b, c, p, p["qty"], 118.40, "d", 1400, "x")
    assert b["trades"][0]["pct"] == pytest.approx(13.5, abs=.06)

def test_risk_is_one_percent_and_position_capped():
    c, b = free(), engine.new_book(CFG)
    p = engine.open_position(b, c, "KR", "A", 100, 92.5, "d", 1, 2e7, 5, "half")
    assert p["cost"] == pytest.approx(2000000) and p["risk"] <= 200000
    b = engine.new_book(CFG)
    p = engine.open_position(b, c, "KR", "A", 100, 92.5, "d", 1, 2e7, 1, "half")
    assert p["risk"] == pytest.approx(200000)
    assert engine.open_position(b, c, "KR", "B", 100, 91, "d", 1, 2e7, 5, "half") is None

def test_stop_wins_when_both_touched_and_gap_down_fills_at_open():
    c, b = free(), engine.new_book(CFG)
    p = engine.open_position(b, c, "KR", "A", 100, 95, "d", 1, 2e7, 5, "half")
    engine.manage_bar(b, c, p, 100, 120, 90, "d", 1); assert b["trades"][0]["R"] == -1
    p = engine.open_position(b, c, "KR", "A", 100, 95, "d", 1, 2e7, 5, "half")
    engine.manage_bar(b, c, p, 90, 91, 89, "d", 1); assert b["trades"][1]["R"] == -2

def test_hoffman():
    rows = [(100 + i, 101.2 + i, 99.8 + i, 101 + i) for i in range(80)]
    red = rows + [(180.2, 182, 179.9, 180.4)]; b = Bars(frame(red))
    q = hoffman_setup(b, 80); assert q["entry"] == 182 and q["stop"] == 179.9 and "IRB" in q["why"]
    b = Bars(frame(red + [(181, 183, 180.8, 182.8)]))
    assert (hoffman_setup(b, 81) or {"made": 0})["made"] != 80
    down = [(200 - i, 200.2 - i, 198.8 - i, 199 - i) for i in range(80)] + [(120.2, 122, 119.9, 120.4)]
    assert hoffman_setup(Bars(frame(down)), 80) is None

def test_jeafx_zone():
    base = [(100, 100.6, 99.4, 100)] * 5 + [(100, 102, 99.8, 100.5), (100.5, 101, 99.5, 100)]
    z = base + [(100, 100.2, 99, 99.2), (99.1, 103.5, 99, 103.2), (103.3, 106, 103, 105.5), (105.5, 108, 105, 107)]
    q = jeafx_zone(Bars(frame(z)), len(z) - 1)
    assert q["entry"] == 100.2 and q["stop"] == pytest.approx(99 * .999)
    assert jeafx_zone(Bars(frame(z + [(106, 106, 100.1, 101)])), len(z)) is None

def test_no_future_peeking():
    d = walk(3); full = Bars(d)
    for i in range(100, 690, 7):
        cut = Bars(d.iloc[:i + 1])
        assert hoffman_setup(full, i) == hoffman_setup(cut, i)
        assert jeafx_zone(full, i) == jeafx_zone(cut, i)
        assert trendline_broken(full, i) == trendline_broken(cut, i)

def m5_day(seed, days=38, p0=50000):
    r = np.random.default_rng(seed); idx = []
    for d in pd.bdate_range("2026-08-03", periods=days):
        idx += list(pd.date_range(d + pd.Timedelta(hours=9), periods=77, freq="5min", tz="Asia/Seoul"))
    n = len(idx); c = p0 * np.exp(np.cumsum(r.normal(.0002, .003, n))); o = np.r_[p0, c[:-1]]
    f = pd.DataFrame({"Open": o, "High": np.maximum(o, c) * (1 + abs(r.normal(0, .0015, n))),
        "Low": np.minimum(o, c) * (1 - abs(r.normal(0, .0015, n))), "Close": c, "Volume": r.integers(1e3, 1e5, n) * 1.0}, index=idx)
    h = f.resample("1h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
    return Bars(f), Bars(h)

def test_day_trades_close_same_day_and_cash_balances():
    m5 = {str(i): m5_day(i) for i in range(12)}; seen = {}; cfg = copy.deepcopy(CFG); cfg["단타"]["확실한_자리만"] = False; cfg["위험관리"]["호프먼_비용_최대_비중"] = 1
    for key, meta in engine.BOOKS.items():
        b = engine.new_book(CFG)
        for d in pd.bdate_range("2026-08-03", periods=38).strftime("%Y-%m-%d"):
            engine.day_trades(b, meta, cfg, d, m5, 5)
            assert not b["positions"]
        for t in b["trades"]: assert t["in"][:10] == t["out"][:10] and t["in"] <= t["out"] and t["why"] and len(t["log"]) >= 2 and t["kind"] == "day"
        assert b["cash"]["KR"] == pytest.approx(1e7 + sum(t["pnl"] for t in b["trades"]), abs=len(b["trades"]) + 1)
        seen[key] = len(b["trades"])
    print(seen); assert seen["hoffman"] > 0 and seen["jeafx"] > 0

@pytest.fixture
def fake(monkeypatch, tmp_path):
    for n, p in (("STATE", "state.json"), ("VIEW", "data.json"), ("BT", "backtest.json")): monkeypatch.setattr(bot, n, tmp_path / p)
    monkeypatch.setattr(bot, "REPORT", tmp_path / "report.md"); monkeypatch.setattr(bot, "save_charts", lambda *a: None); monkeypatch.setattr(bot.daily, "picture", lambda *a: False)
    names = dict(list(bot.FALLBACK.items())[:29])
    prices = {}
    def hist(t, warn=None, **kw):
        if kw.get("interval") == "5m": return None
        if t not in prices:
            prices[t] = walk(zlib.crc32(t.encode()), 780, 1400 if t == "KRW=X" else 60000 if t.endswith("KS") else 300)
            if t == "KRW=X": prices[t][["Open", "High", "Low", "Close"]] = 1400.0
            prices[t].index = pd.to_datetime(prices[t].index)
            if t == "JEPQ": prices[t].iloc[::21, prices[t].columns.get_loc("Dividends")] = 2.0
        return prices[t].copy()
    monkeypatch.setattr(bot, "history", hist); monkeypatch.setattr(bot, "kr_universe", lambda n, w: names)
    return tmp_path

def check_books(state):
    for b in state["books"].values():
        spent = sum(p["cost"] - p["back"] for p in b["positions"])
        assert sum(b["cash"].values()) == pytest.approx(2e7 + sum(t["pnl"] for t in b["trades"]) - spent, abs=len(b["trades"]) + 2)
        assert min(b["cash"].values()) > -1
        assert sum(p["mkt"] == "KR" for p in b["positions"]) <= 5 and sum(p["mkt"] == "US" for p in b["positions"]) <= 5

def test_live_catches_up_same_as_daily(fake, monkeypatch):
    """며칠 밀려서 한꺼번에 돌려도 매일 돌린 것과 결과가 같아야 함."""
    monkeypatch.setattr(sys, "argv", ["bot.py"]); days = list(pd.bdate_range("2025-06-02", periods=250).strftime("%Y-%m-%d"))
    def go(seq):
        for f in (bot.STATE, bot.STATE.parent / "wall.json"): f.unlink(missing_ok=True)  # 앞 시험의 월가 기록이 섞이지 않게
        for d in seq:
            monkeypatch.setattr(bot, "closed_until", lambda now, d=d: {"KR": d, "US": d}); bot.main()
        return json.loads(bot.STATE.read_text())
    a = go(days); b = go([days[0], days[100], days[-1]])
    assert a == b; check_books(a)
    assert sum(len(x["trades"]) for x in a["books"].values()) > 20
    n = len(a["books"]["hoffman"]["equity"]); assert go(days + [days[-1]])["books"]["hoffman"]["equity"][-1] == a["books"]["hoffman"]["equity"][-1] and n > 200

def test_backtest(fake, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["bot.py", "--backtest", "2024-08-01"])
    monkeypatch.setattr(bot, "closed_until", lambda now: {"KR": "2026-11-30", "US": "2026-11-30"}); bot.main()
    v = json.loads(bot.BT.read_text()); assert v["bench"] and v["books"]["hoffman"]["stats"]["trades"] > 0
    (Path("/tmp/demo.json")).write_text(json.dumps(v))

def test_split_does_not_change_value():
    c = free(); d = walk(5, 100); b = engine.new_book(CFG)
    p = engine.open_position(b, c, "US", "VOO", 200, 190, "d", 1, 2e7, 2, "half")
    last = d.index[-1]; d.loc[last, ["Open", "High", "Low", "Close"]] = [100, 101, 99, 100.]; d.loc[last, "Stock Splits"] = 2
    before = p["qty"] * 200
    engine.process_day(b, engine.BOOKS["hoffman"], c, "US", last, {"VOO": Bars(d)}, 1, [])
    assert p["qty"] * p["last"] == pytest.approx(before) and p["stop"] == 95

def test_event():
    assert engine.event_soon(CFG, "US", "2027-01-26") == "FOMC" and engine.event_soon(CFG, "US", "2027-01-27") is None

def test_exit_modes():
    c = free()
    def go(mode, bars, goal=None):
        b = engine.new_book(CFG); p = engine.open_position(b, c, "KR", "A", 100, 95, "d", 1, 2e7, 5, mode, goal=goal)
        for x in bars:
            if p in b["positions"]: engine.manage_bar(b, c, p, *x, "d", 1)
        return b
    b = go("trail", [(100, 108, 99), (107, 107, 101)]); assert b["trades"][0]["exit"] == 104      # 8 벌었을 때 50% 보호
    b = go("trail", [(100, 113, 99), (112, 112, 101)]); assert b["trades"][0]["exit"] == pytest.approx(110.4)  # 80%
    b = go("target", [(100, 116, 99)], 120); assert b["positions"] and b["positions"][0]["stop"] == 95
    b = go("target", [(100, 121, 99)], 120); assert b["trades"][0]["R"] == 4
    b = go("half", [(100, 111, 99), (109, 109, 99)]); assert b["trades"][0]["R"] == 1
    b = go("half", [(100, 106, 99), (100, 100, 94)]); assert "되돌림" in b["trades"][0]["loss"]

def test_same_entries_for_both_exits(fake, monkeypatch):
    """매도만 다르고, 첫 매수는 원래 방식과 내 매도 방식이 같아야 함."""
    test_backtest(fake, monkeypatch); v = json.loads(bot.BT.read_text())["books"]
    for a in ("hoffman", "jeafx"):
        x, y = min(v[a]["trades"], key=lambda t: (t["in"], t["sym"])), min(v[a + "_my"]["trades"], key=lambda t: (t["in"], t["sym"]))
        assert (x["sym"], x["in"], x["entry"]) == (y["sym"], y["in"], y["entry"])

def test_daily_adds_up_to_capital(tmp_path):
    import daily
    b = {k: {"equity": [["2027-01-04", 20100000], ["2027-01-05", 19950000], ["2027-01-06", 19950000]]} for k in engine.BOOKS}
    r = daily.rows(b, 20000000)
    assert [x["hoffman"] for _, x in r] == [(100000, 20100000), (-150000, 19950000), (0, 19950000)]
    assert "**-150,000**<br>19,950,000원" in "\n".join(daily.markdown(b, 20000000, None))

def test_ready_score():
    import ready
    r = np.random.default_rng(1)
    mk = lambda mean, n: {"trades": [{"kind": "day", "in": str(d), "R": float(x)} for d, x in zip(pd.date_range("2027-01-01", periods=n).date, r.normal(mean, 1, n))]}
    st = {"ret": 5.0, "mdd": -4.0}
    go = lambda b, days=120, hold=1.0, s=st: ready.check(dict.fromkeys(engine.BOOKS, b), dict.fromkeys(engine.BOOKS, s), days, hold)[0]
    good = go(mk(.6, 120)); assert good["score"] == 100 and good["passed"] == 5 and "검토" in good["verdict"]
    lucky = go(mk(0, 120)); assert lucky["passed"] == 4 and "불가" in lucky["verdict"]
    first = go(mk(2, 2), days=1); assert first["luck"] is None and first["score"] <= 1 and first["passed"] == 0
    assert go(mk(.6, 120), hold=9.0)["passed"] == 4 and go(mk(.6, 120), s={"ret": 5.0, "mdd": -15.0})["passed"] == 4
    # 실력이 전혀 없을 때 '우연이 아님'으로 잘못 통과하는 비율
    wrong = np.mean([ready.not_luck(mk(0, 100)["trades"], 1000) >= 97.5 for _ in range(300)]); print("오판", wrong); assert wrong < .06

def test_rsi_is_recorded_without_future():
    from strategies import rsi_note
    d = walk(3); full = Bars(d)
    assert 0 <= full.rsi.min() and full.rsi.max() <= 100
    for i in range(100, 690, 37): assert rsi_note(full, i) == rsi_note(Bars(d.iloc[:i + 1]), i)
    up = Bars(frame([(100 + i, 101 + i, 99.5 + i, 100.5 + i) for i in range(40)])); assert up.rsi[-1] == 100
