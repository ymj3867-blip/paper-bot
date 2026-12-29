import copy
import pytest
import engine, crash
from strategies import Bars
from test_bot import CFG, frame, m5_day
from test_crash import index

K, H, J = engine.Costs(CFG, "KR"), engine.BOOKS["hoffman"], engine.BOOKS["jeafx"]

def test_cost_share_is_real_share_of_loss():
    b = engine.new_book(CFG); p = engine.open_position(b, CFG, "KR", "A", 100, 97, "d", 1, 2e7, 5, "trail"); q = p["qty"]
    engine.manage_bar(b, CFG, p, 100, 100, 90, "d", 1)
    assert K.share(100 * (1 + K.slip), 97) == pytest.approx(1 - 3 * q / -b["trades"][0]["pnl"], abs=1e-4)

def test_only_hoffman_skips():
    s = lambda meta, sym="A", stop=95, up=True: engine.skip(CFG, meta, K, sym, 100, stop, up)
    assert not s(H) and not s(H, up=None) and not s(H, up=False)      # 약한 시장에서 쉬기는 재시험에서 탈락해 꺼 둠
    assert s(H, stop=99) and s(H, sym="VOO")
    assert not s(J, up=False) and not s(J, stop=99) and not s(J, sym="VOO")

def buy(meta, last, stop=95.0):
    d = frame([(100, 101, 99, 100)] * 60 + [(100, 110, 99, 108)]); day = d.index[-1]
    b = engine.new_book(CFG); b["equity"] = [["2025-01-01", 20_000_000]]
    b["pendings"] = [{"sym": "A", "mkt": "KR", "type": "stop", "date": "x", "entry": 102.0, "stop": stop, "goal": None, "why": ""}]
    ix = index([100] * 59 + [last, 120]); ix.idx = d.index; ix.pos = {t: i for i, t in enumerate(d.index)}   # 당일 급등은 쓰이면 안 됨
    engine.process_day(b, meta, CFG, "KR", day, {"A": Bars(d), "069500": ix}, 1.0, []); return len(b["positions"])

def test_weak_market_uses_yesterdays_close(monkeypatch):
    monkeypatch.setitem(CFG["위험관리"], "호프먼_약한_시장에서_쉬기", True)     # 다시 켜도 전날 종가만 보는지
    assert buy(H, 101) == 1 and buy(H, 99) == 0 and buy(J, 99) == 1 and buy(H, 101, 101.0) == 0

def test_old_config_keeps_old_rules():
    c = copy.deepcopy(CFG)
    for k in list(c["위험관리"]):
        if k.startswith("호프먼"): del c["위험관리"][k]
    assert not engine.skip(c, H, K, "VOO", 100, 99.5, False)

def test_close_buying_needs_the_close_to_hold():
    up, dip = {"type": "stop", "entry": 100, "stop": 95}, {"type": "limit", "entry": 100, "stop": 95}
    f = lambda q, h, l, c: engine.close_fill(q, h, l, c, .03)
    assert f(up, 103, 98, 102) == 102 and f(up, 103, 98, 99) is None and f(up, 110, 98, 108) is None
    assert f(dip, 103, 99, 101) == 101 and f(dip, 103, 94, 94) is None and f(dip, 105, 101, 102) is None

def test_day_trade_only_in_rare_spots():
    s = lambda stop=95, up=True, size=1.0: engine.sure(CFG, K, 100, stop, up, size)
    assert s() and not s(up=False) and not s(up=None) and not s(stop=99) and not s(size=.5) and CFG["단타"]["하루_최대_횟수"] == 1
