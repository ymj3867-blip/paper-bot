import numpy as np, pandas as pd, pytest
import crash, engine, ai_book
from strategies import Bars
from test_bot import CFG, frame, free, walk

def index(closes, start="2025-01-01"):
    c = np.array(closes, float); i = [str(x.date()) for x in pd.bdate_range(start, periods=len(c))]
    return Bars(pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1.}, index=i))

def test_turns_on_and_off():
    a = crash.alarms([100] * 30 + [95.9] + [96] * 3 + [101]); assert not any(a[:30]) and all(a[30:34]) and not a[34]
    a = crash.alarms([100] * 30 + [98.4, 96.8, 95.2, 93.7, 92.9]); assert a[34] and not a[33]    # 천천히 5일에 7%
    assert not any(crash.alarms([100] * 30 + [97, 98]))

def test_never_uses_todays_or_future_prices():
    c = np.cumprod(1 + np.random.default_rng(1).normal(0, .025, 300)); full = crash.alarms(c)
    assert any(full) and all(crash.alarms(c[:n])[-1] == full[n - 1] for n in range(30, 300, 17))
    b = index([100] * 30 + [90, 90]); d = {"069500": b}
    assert crash.scale(d, "KR", b.idx[30]) == 1 and crash.scale(d, "KR", b.idx[31]) == .5

def test_korea_watches_us_but_not_the_other_way():
    b = index([100] * 30 + [90, 90]); calm = index([100] * 32); day = b.idx[31]
    assert crash.scale({"069500": calm, "VOO": b}, "KR", day) == .5 and crash.scale({"069500": b, "VOO": calm}, "US", day) == 1
    assert crash.scale({}, "KR", day) == 1

def test_books_buy_half_during_alarm():
    d = frame([(100, 101, 99, 100)] * 60 + [(100, 110, 99, 108)]); day = d.index[-1]; got = {}; cfg = free(); cfg["위험관리"]["호프먼_약한_시장에서_쉬기"] = False    # 이 테스트는 절반 매수만 확인
    for name, last in (("calm", 100), ("crash", 90)):
        b = engine.new_book(CFG); b["equity"] = [["2025-01-01", 20_000_000]]
        b["pendings"] = [{"sym": "A", "mkt": "KR", "type": "stop", "date": "x", "entry": 102.0, "stop": 95.0, "goal": None, "why": ""}]
        ix = index([100] * 59 + [last, last]); ix.idx = d.index
        engine.process_day(b, engine.BOOKS["hoffman"], cfg, "KR", day, {"A": Bars(d), "069500": ix}, 1.0, []); got[name] = b["positions"][0]
    assert got["crash"]["cost"] == pytest.approx(got["calm"]["cost"] / 2) and "폭락 경보" in got["crash"]["why"] and "폭락" not in got["calm"]["why"]

def test_ai_uses_the_same_alarm():
    days = [str(x.date()) for x in pd.bdate_range("2025-01-01", periods=32)]
    p = pd.DataFrame({"mkt": "KR", "sym": "069500", "date": days, "close": [100.] * 30 + [90., 90.]})
    assert ai_book.half(p, "KR", days[30]) == 1 and ai_book.half(p, "KR", days[31]) == .5

def test_reward_is_three_to_one_after_all_costs():
    """목표에 팔리면 손절 때 실제로 잃는 돈의 정확히 3배(내 매도는 절반 매도 시점에 2배)가 남아야 함."""
    for mkt, fx in (("KR", 1.0), ("US", 1400.0)):
        for mode in ("trail", "target"):
            r = []
            for bar in ((100, 100, 90), (100, 200, 99)):
                b = engine.new_book(CFG); p = engine.open_position(b, CFG, mkt, "A", 100, 97, "d", fx, 2e7, 5, mode)
                gross = p["entry"] + 3 * (p["entry"] - 97); assert p["target"] > gross
                engine.manage_bar(b, CFG, p, *bar, "d", fx); r.append(b["trades"][0])
            assert r[0]["R"] == -1 and r[1]["R"] == 3 and r[1]["pnl"] == pytest.approx(-3 * r[0]["pnl"], abs=4)
        b = engine.new_book(CFG); p = engine.open_position(b, CFG, mkt, "A", 100, 97, "d", fx, 2e7, 5, "half")
        engine.manage_bar(b, CFG, p, 100, 200, 99, "d", fx); engine.manage_bar(b, CFG, p, 104, 104, 90, "d", fx)
        assert b["trades"][0]["R"] == 1                         # 절반 2배 + 절반 진짜 본전

def test_jeafx_skips_when_goal_is_not_enough_after_costs():
    k = engine.Costs(CFG, "KR"); buy = lambda goal: engine.open_position(engine.new_book(CFG), CFG, "KR", "A", 100, 98, "d", 1, 2e7, 5, "target", goal=goal)
    need = k.reward(100 * (1 + k.slip), 98, 3); assert need > 106 and buy(106.1) is None and buy(need + .01)
