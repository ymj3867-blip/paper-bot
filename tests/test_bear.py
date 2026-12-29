import copy, json
import numpy as np, pandas as pd, pytest
from test_bot import CFG, fake
from test_record import go, DAYS
import bear, bot, compare, engine
from strategies import Bars

IDX = [str(d.date()) for d in pd.bdate_range("2026-01-05", periods=260)]
def bars(c): c = np.asarray(c, float); return Bars(pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * .99, "Close": c, "Volume": 1e6, "Dividends": 0., "Stock Splits": 0.}, index=IDX))
UP, DOWN = np.linspace(100, 200, 260), np.linspace(200, 100, 260)

def fill(index, stocks, cfg=CFG):
    """마지막 날에 모든 종목의 매수 대기가 체결되도록."""
    b = engine.new_book(cfg); d = {"069500": bars(index), **{f"{i:06d}": bars(s) for i, s in enumerate(stocks)}}; day = IDX[-1]
    b["pendings"] = [{"sym": f"{i:06d}", "mkt": "KR", "type": "stop", "date": IDX[-2], "entry": float(s[-1]), "stop": float(s[-1]) * .95, "goal": None, "why": ""} for i, s in enumerate(stocks)]
    engine.process_day(b, engine.BOOKS["jeafx"], cfg, "KR", day, d, 1., [], None); return b

def test_keeps_70_percent_cash_and_only_strong_stocks():
    b = fill(DOWN, [UP] * 5 + [DOWN]); held = sum(p["cost"] for p in b["positions"])
    assert 0 < held <= 3e6 * 1.001 and b["cash"]["KR"] >= 7e6 * .999 and all(p["sym"] != "000005" for p in b["positions"]) and "하락장" in b["positions"][0]["why"]
    assert not fill(DOWN, [DOWN] * 3)["positions"]

def test_normal_market_unchanged():
    off = copy.deepcopy(CFG); off["하락장"]["사용"] = False
    assert fill(UP, [UP] * 5) == fill(UP, [UP] * 5, off); a, b = fill(DOWN, [UP] * 5), fill(DOWN, [UP] * 5, off); assert b["cash"]["KR"] < a["cash"]["KR"]

def test_uses_only_yesterday():
    c = UP.copy(); c[-1] = 1; assert bear.rule(CFG, {"069500": bars(c)}, "KR", IDX[-1]) is None and bear.rule(CFG, {"069500": bars(c)}, "KR", "2099-01-01")
    assert bear.gap(bars(UP), IDX[150]) is None

def test_pass_needs_real_profit(fake, monkeypatch):
    monkeypatch.setattr(compare, "LOOKS", [20]); monkeypatch.setattr(compare, "NEED_TRADES", 0); monkeypatch.setattr(compare, "luck", lambda x: [99.9] * x.shape[1])
    go(monkeypatch, DAYS[:30]); c = json.loads(bot.VIEW.read_text())["compare"]; t = json.loads(bot.STATE.read_text())["compare"]["tests"][0]; won = {r["key"]: dict(map(tuple, r["path"])).get(t["date"], 2e7) > 2e7 for r in c["rows"]}
    assert t["date"] == DAYS[20] and {k for k in t["ok"]} <= {k for k, w in won.items() if w} and all(k in t["ok"] for k, w in won.items() if w and k != "long") and not all(won.values())
