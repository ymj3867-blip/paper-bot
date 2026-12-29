import copy
import pandas as pd, pytest
from test_bot import CFG, frame, free, m5_day
from test_ai_book import market, run
import ai_book, bot, engine, limits, json
from test_bot import fake
from test_record import go, DAYS
from strategies import Bars

M = engine.BOOKS["hoffman"]
FIVE = copy.deepcopy(CFG); FIVE["위험관리"]["하루_최대_손실_비율"] = .05

def pos(sym, last=100.0, stop=95.0, qty=60000 / 5, mkt="KR"):
    return {"sym": sym, "mkt": mkt, "kind": "swing", "qty": qty, "last": last, "stop": stop, "fx": 1.0}

def test_room_counts_todays_loss_and_open_stops():
    b = engine.new_book(CFG); b["equity"] = [["2026-01-01", 20_000_000]]
    assert engine.loss_room(b, FIVE, "KR", "2026-01-02") == pytest.approx(1_000_000)
    b["cash"]["KR"] -= 300_000                                    # 오늘 먼저 끝난 시장에서 잃음
    assert engine.loss_room(b, FIVE, "US", "2026-01-02") == pytest.approx(700_000)
    b["cash"]["KR"] -= 1_200_000; b["positions"].append(pos("A"))  # 손절되면 약 6만 원
    assert engine.loss_room(b, FIVE, "KR", "2026-01-02") == pytest.approx(640_000, abs=4_000)  # 파는 비용만큼 조금 더 잡음
    b["positions"][0]["stop"] = 110                               # 이미 이익을 지킨 손절선은 위험 0
    assert engine.loss_room(b, FIVE, "KR", "2026-01-02") == pytest.approx(700_000)

def fill(limit, n=5):
    c = free(); c["위험관리"]["하루_최대_손실_비율"] = limit
    d = frame([(100, 101, 99, 100)] * 60 + [(100, 110, 99, 108)]); data = {f"S{i}": Bars(d) for i in range(n)}
    b = engine.new_book(CFG); b["equity"] = [["2025-01-01", 20_000_000]]; day = d.index[-1]
    b["pendings"] = [{"sym": s, "mkt": "KR", "type": "stop", "date": "x", "entry": 102.0, "stop": 95.0, "goal": None, "why": ""} for s in data]
    engine.process_day(b, M, c, "KR", day, data, 1.0, [])
    return b

def test_new_buys_stop_at_limit():
    assert len(fill(.05)["positions"]) == 5                      # 1%씩 5종목은 5% 안
    b = fill(.02); assert 1 <= len(b["positions"]) < 5 and sum(p["risk"] for p in b["positions"]) <= 400_000 and len(b["blocked"]) == 5 - len(b["positions"])
    assert not fill(.005)["positions"]

def test_day_trades_respect_room():
    m5 = {str(i): m5_day(i) for i in range(12)}; n = {}; cfg = free(); cfg["단타"]["확실한_자리만"] = False
    for room in (float("inf"), 0):
        b = engine.new_book(CFG)
        for d in pd.bdate_range("2026-08-03", periods=38).strftime("%Y-%m-%d"): engine.day_trades(b, M, cfg, d, m5, 5, None, room)
        n[room] = len(b["trades"])
    assert n[0] == 0 < n[float("inf")]

def test_ai_rests_after_bad_day(monkeypatch, tmp_path):
    d = market(True); cal = sorted(d["date"].unique())[:117]; d = d[d["date"] <= cal[-1]].copy(); last = d["date"] == cal[-1]
    a, _ = run(monkeypatch, tmp_path / "a", d); assert a["pendings"]
    d.loc[last, "close"] *= .9
    s, _ = run(monkeypatch, tmp_path / "b", d); e = s["equity"]
    assert -10 < (e[-1][1] / e[-2][1] - 1) * 100 <= -3 and s["stage"] == "live" and not s["pendings"]

def test_twin_runs_side_by_side(fake, monkeypatch):
    """한도가 같으면 결과도 완전히 같고, 아주 낮으면 비교용만 매수가 막힘."""
    def play(other):
        c = copy.deepcopy(CFG); c["위험관리"]["비교할_하루_손실_비율"] = other; (fake / "config.json").write_text(json.dumps(c)); (fake / "docs").mkdir(exist_ok=True)
        monkeypatch.setattr(bot, "ROOT", fake); bot.STATE.unlink(missing_ok=True); go(monkeypatch, DAYS); return json.loads(bot.STATE.read_text())
    a = play(.03); strip = lambda bs: {k: {x: y for x, y in b.items() if x != "feed"} for k, b in bs.items()}
    assert strip(a["books"]) == strip(a["twin"]["books"]) and sum(len(b["trades"]) for b in a["books"].values()) > 0
    z = play(.001); assert strip(z["books"]) == strip(a["books"]) and any(b["blocked"] for b in z["twin"]["books"].values())
    v = json.loads(bot.VIEW.read_text())["limits"]; assert "막은 매수가" in v["say"] and "하루 손실 한도 비교" in bot.REPORT.read_text()

def test_changing_limit_restarts_from_same_line():
    CFG = copy.deepcopy(globals()['CFG']); CFG['위험관리']['비교할_하루_손실_비율'] = .02
    s = {"books": {k: engine.new_book(CFG) for k in engine.BOOKS}}; _, t = limits.start(CFG, s); t["hoffman"]["cash"]["KR"] = 0
    assert limits.start(CFG, s)[1]["hoffman"]["cash"]["KR"] == 0
    c = copy.deepcopy(CFG); c["위험관리"]["비교할_하루_손실_비율"] = .01; assert limits.start(c, s)[1]["hoffman"]["cash"]["KR"] == 1e7
