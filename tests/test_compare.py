import json
import numpy as np, pandas as pd, pytest
from test_bot import fake
from test_record import go, DAYS
import bot, compare, mix, trend, vwap, wall


def test_same_start_and_all_nine(fake, monkeypatch):
    go(monkeypatch, DAYS[:20]); s = json.loads(bot.STATE.read_text()); s.pop("compare"); bot.STATE.write_text(json.dumps(s))
    go(monkeypatch, [DAYS[20]]); s = json.loads(bot.STATE.read_text()); v = json.loads(bot.VIEW.read_text()); c = v["compare"]
    assert c["since"] == DAYS[20] and len(c["rows"]) == 9 and all(r["ret"] == r["index"] == r["mdd"] == 0 for r in c["rows"])
    assert v["limits"] and all(v.get(k) for k in ("mix", "trend", "wall", "vwap"))
    go(monkeypatch, DAYS[21:40]); s = json.loads(bot.STATE.read_text()); c = json.loads(bot.VIEW.read_text())["compare"]
    assert c["days"] == 19 and c["since"] == DAYS[20]
    for r in c["rows"][:]:
        if r["key"] in s["books"]:
            e = s["books"][r["key"]]["equity"]; base = next(x for d, x in e if d == DAYS[20])
            assert r["ret"] == pytest.approx((e[-1][1] / base - 1) * 100, abs=.01) and r["path"][-1][1] == pytest.approx(e[-1][1] / base * 2e7, abs=1)
    assert c["line"][-1][1] == pytest.approx(2e7 * (1 + c["both"] / 100), abs=2000)
    assert "한눈에 비교" in bot.REPORT.read_text() and len(bot.REPORT.read_text()) < 60000


def test_won_dollar_never_touches_korea():
    from test_bot import CFG
    import numpy as np
    from strategies import Bars
    idx = [str(d.date()) for d in pd.bdate_range("2026-01-05", periods=300)]
    mk = lambda p: Bars(pd.DataFrame({"Open": p, "High": p, "Low": p, "Close": p, "Volume": 1e6, "Dividends": 0.0, "Stock Splits": 0.0}, index=idx))
    D = {"069500": mk(np.r_[np.linspace(90, 100, 260), np.full(40, 100.)]), "VOO": mk(np.r_[np.linspace(90, 100, 260), np.full(40, 100.)])}
    fx = lambda d: 1000. + 10 * max(0, idx.index(d) - 265)
    t, m, w = trend.new(), mix.new(CFG), vwap.new()
    for d in idx[262:]:
        l = {"KR": d, "US": d}
        trend.step(t, CFG, D, fx, l); mix.step(m, CFG, D, fx, l, []); vwap.step(w, CFG, D, {"KR": [], "US": []}, fx, l, dict, dict)
    assert t["m"]["KR"]["now"] == pytest.approx(1e7, rel=.002) and t["m"]["US"]["now"] > 1.3e7
    assert m["hold"]["KR"]["now"] == pytest.approx(8e6, rel=.002) and w["bench"]["KR"]["now"] == pytest.approx(1e7, rel=.002) and w["bench"]["US"]["now"] > 1.3e7


def test_later_account_counts_from_its_own_day(fake, monkeypatch):
    go(monkeypatch, DAYS[:5]); s = json.loads(bot.STATE.read_text()); s["compare"]["base"].pop("vwap"); bot.STATE.write_text(json.dumps(s))
    go(monkeypatch, DAYS[5:8]); c = json.loads(bot.VIEW.read_text())["compare"]; r = next(x for x in c["rows"] if x["key"] == "vwap")
    assert c["since"] == DAYS[0] and r["path"][0][0] == DAYS[5] and "부터" in r["say"] and c["days"] == 7


def test_luck_blocks_lucky_winner_but_not_real_skill():
    r = np.random.default_rng(1); lucky = plain = skill = 0
    for _ in range(200):
        common = r.normal(0, .006, (100, 1)); x = common + r.normal(0, .008, (100, 9)); p = compare.luck(x, rounds=800); lucky += max(p) >= compare.BAR
    for _ in range(40):
        x = r.normal(0, .008, (200, 9)); x[:, 3] += .003; p = compare.luck(x, rounds=800); skill += p[3] >= compare.BAR
    print("가짜 1등 통과", lucky / 200, "진짜 통과", skill / 40); assert lucky / 200 < .04 and skill / 40 > .8


def test_checked_only_on_fixed_days(fake, monkeypatch):
    monkeypatch.setattr(compare, "LOOKS", [20, 30]); go(monkeypatch, DAYS[:20])
    c = json.loads(bot.VIEW.read_text())["compare"]; assert c["days"] == 19 and c["rows"][0]["sure"] is None and "아직 1등은 없어요" in c["text"]
    go(monkeypatch, DAYS[20:29]); s = json.loads(bot.STATE.read_text())["compare"]["tests"]; assert [x["look"] for x in s] == [20] and s[0]["date"] == DAYS[20] and len(s[0]["sure"]) == 9
    go(monkeypatch, DAYS[29:35]); s = json.loads(bot.STATE.read_text())["compare"]["tests"]; assert [x["look"] for x in s] == [20, 30]
