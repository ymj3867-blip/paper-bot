import copy, json
import numpy as np, pandas as pd, pytest
from test_bot import CFG, fake
from test_record import go, DAYS
from test_learn import panel
import ai_book, bot, learn


def market(edge, days=130, seed=1, syms=20):
    d = panel(edge, days, syms, seed); d["dividend"] = 0.0; d["name"] = "종목" + d["sym"]
    b = d[d["sym"] == "000000"].assign(sym="069500", name="지수")
    return pd.concat([d, b], ignore_index=True)

def run(monkeypatch, path, d, cuts=(None,)):
    path.mkdir(exist_ok=True); cal = sorted(d["date"].unique())
    for c in cuts:
        part = d if c is None else d[d["date"] <= cal[c]]
        monkeypatch.setattr(ai_book, "load", lambda f: part)
        v = ai_book.step(path, path / "ai.json", CFG)
    return json.loads((path / "ai.json").read_text())["markets"]["KR"], v

def test_opens_only_after_passing_and_trades_as_tested(monkeypatch, tmp_path):
    d = market(True); s, v = run(monkeypatch, tmp_path / "a", d); cal = sorted(d["date"].unique())
    assert s["looks"][0]["days"] == 105 and s["looks"][0]["ok"] and s["stage"] == "live" and s["opened"] == cal[109]
    assert s["trades"] and min(t["in"] for t in s["trades"]) == cal[110]
    px = d.set_index(["sym", "date"]); slip = CFG["비용"]["미끄러짐"]
    for t in s["trades"]:                      # 시가 매수, 5거래일째 종가 매도
        assert cal.index(t["out"]) - cal.index(t["in"]) == 4
        assert t["entry"] == pytest.approx(px.loc[(t["sym"], t["in"]), "open"] * (1 + slip), abs=1e-3)
        assert t["exit"] == pytest.approx(px.loc[(t["sym"], t["out"]), "close"] * (1 - slip), abs=1e-3)
    spent = sum(p["cost"] - p["back"] for p in s["positions"])
    assert s["cash"] == pytest.approx(ai_book.START + sum(t["pnl"] for t in s["trades"]) - spent, abs=len(s["trades"])) and s["cash"] >= 0
    assert v[0]["stage"] == "live" and v[1]["stage"] == "wait" and "가상" in "\n".join(ai_book.markdown(v))

def test_daily_equals_catch_up_so_no_peeking(monkeypatch, tmp_path):
    d = market(True, 120)
    assert run(monkeypatch, tmp_path / "a", d)[0] == run(monkeypatch, tmp_path / "b", d, [50, 108, 109, 110, 111, 114, 119])[0]

def test_noise_never_opens(monkeypatch, tmp_path):
    s, v = run(monkeypatch, tmp_path / "n", market(False, 235, 5, 10))
    assert s["stage"] == "failed" and len(s["looks"]) == 4 and s["opened"] is None and "다시 설계" in v[0]["text"]

def test_drop_stops_buying(monkeypatch, tmp_path):
    d = market(True, 125); cal = sorted(d["date"].unique()); crash = d["date"] >= cal[114]
    d.loc[crash, ["open", "close"]] *= .5
    s, v = run(monkeypatch, tmp_path / "c", d)
    assert s["stage"] == "stopped" and not s["pendings"] and not s["positions"] and "멈춤" in v[0]["text"]

def test_setting_change_voids_pass(monkeypatch, tmp_path):
    d = market(True, 115); s, _ = run(monkeypatch, tmp_path / "s", d); assert s["stage"] == "live"
    monkeypatch.setattr(ai_book, "RULES", {"x": 1}); s, v = run(monkeypatch, tmp_path / "s", d)
    assert s["stage"] == "wait" and s["attempt"] == 2 and v[0]["need"] > ai_book.bar(1)
    assert json.loads((tmp_path / "s/ai.json").read_text())["old"][0]["KR"]["trades"] is not None

def test_split_and_dividend():
    s = ai_book.fresh(); s |= {"opened": "a", "bench": [["a", ai_book.START, 100.0]]}; c = copy.deepcopy(CFG); c["비용"] = dict.fromkeys(c["비용"], 0)
    s["pendings"] = [{"sym": "X", "name": "X", "p": .6}]; r = lambda o, cl, sp=0, dv=0: {"open": o, "close": cl, "split": sp, "dividend": dv}
    ai_book.trade_day(s, "KR", "b", {"X": r(100, 100), "069500": r(100, 100)}, c); v = ai_book.value(s); assert v == pytest.approx(ai_book.START)
    ai_book.trade_day(s, "KR", "c", {"X": r(50, 50, 2), "069500": r(50, 50, 2)}, c)
    assert ai_book.value(s) == pytest.approx(v) and s["bench"][-1][1] == pytest.approx(ai_book.START)
    q = s["positions"][0]["qty"]; ai_book.trade_day(s, "KR", "d", {"X": r(49, 49, 0, 1)}, c); assert ai_book.value(s) == pytest.approx(v) and q > 0

def test_final_gate():
    r = np.random.default_rng(0)
    def book(mean):
        e = ai_book.START * np.cumprod(np.r_[1, 1 + r.normal(mean, .004, 100)])
        return ai_book.fresh() | {"equity": [["d", x] for x in e], "bench": [["d", ai_book.START, 1]] * 101, "trades": [1] * 120}
    assert all(x["ok"] for x in ai_book.live_check(book(.003))[0]) and not all(x["ok"] for x in ai_book.live_check(book(0))[0])

def test_inside_bot(fake, monkeypatch):
    go(monkeypatch, DAYS[:12]); v = json.loads(bot.VIEW.read_text())
    assert [x["stage"] for x in v["ai"]] == ["wait", "wait"] and "다섯 번째 계좌" in bot.REPORT.read_text() and not v["warnings"][1:]
    before = bot.STATE.read_text(); monkeypatch.setattr(ai_book, "load", lambda f: 1 / 0)
    go(monkeypatch, DAYS[12:14]); assert "AI 가상 계좌를 이번에는" in bot.VIEW.read_text() and bot.STATE.read_text() != before
