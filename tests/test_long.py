import json
import numpy as np, pandas as pd, pytest
from test_bot import CFG, fake, walk
from test_record import go, DAYS
import bot, engine, longhold
from strategies import Bars


def data(n=260):
    idx = [str(d.date()) for d in pd.bdate_range("2027-01-04", periods=n)]
    def mk(price, vol):
        price = price * np.linspace(.99, 1.01, n)                  # 아주 조금씩 오름: 200일선 위
        d = pd.DataFrame({"Open": price, "High": price, "Low": price, "Close": price, "Volume": float(vol),
                          "Dividends": 0.0, "Stock Splits": 0.0}, index=idx)
        return d
    return idx, {**{f"{i:06d}": mk(1000.0 * (i + 1), 1e6 * (i + 1)) for i in range(8)}, "069500": mk(30000.0, 1e6)}


def bars(f): return {k: Bars(v) for k, v in f.items()}
POOL = [f"{i:06d}" for i in range(8)]


K = engine.Costs(CFG, "KR")


def play(f, days, acc=None):
    a = acc or longhold.new(); d = bars(f)
    for x in days: longhold.process(a, CFG, x, d, POOL)
    return a


def flat(f, sym, days, price):
    f[sym].loc[days, ["Open", "High", "Low", "Close"]] = float(price)


def test_buys_top5_above_line_using_only_past():
    idx, f = data()
    f["000000"].loc[idx[230]:, "Volume"] = 1e12                    # 산 당일부터 거래 폭증: 고르는 데 쓰이면 안 됨
    flat(f, "000007", idx[215:], 7000)                             # 거래는 가장 많지만 200일선 아래
    a = play(f, idx[230:240])
    assert [p["sym"] for p in a["stocks"]] == ["000006", "000005", "000004", "000003", "000002"]
    assert a["since"] == idx[230] and len(a["equity"]) == 10 and all(p["cost"] == 4_000_000 for p in a["stocks"])
    assert [p["qty"] for p in a["stocks"]] == [p["qty"] for p in a["hold"]]


def test_waits_when_trend_is_bad():
    idx, f = data()
    for s in POOL[:4]: flat(f, s, idx[215:], 500)
    a = play(f, idx[230:233]); assert a["since"] is None and "4개뿐" in a["wait"] and not a["equity"]
    assert "기다립니다" in "".join(longhold.markdown(longhold.view(a, {}, CFG)))


def test_emergency_exit_loses_twenty_percent_after_costs():
    idx, f = data(); f["000007"].loc[idx[232], "Low"] = 1000.0
    a = play(f, idx[230:234]); p = a["stocks"][0]
    assert not p["qty"] and p["cash"] == pytest.approx(3_200_000) and a["log"][-1]["act"] == "비상 매도"
    assert a["hold"][0]["qty"] > 0
    v = longhold.view(a, {}, CFG)["rows"][-1]; assert v["out"] and v["R"] == -1
    idx, f = data(); flat(f, "000007", idx[232:], 4000)            # 밤사이 반토막: 시가에 팔리고 더 크게 잃음
    p = play(f, idx[230:234])["stocks"][0]; assert p["cash"] < 2_000_000


def test_weekly_line_exit_and_rebuy_next_open():
    idx, f = data(); s = "000007"; fri = next(i for i in range(232, 240) if pd.Timestamp(idx[i]).weekday() == 4)
    base = f[s].loc[idx[229], "Close"]; low = longhold.average(Bars(f[s]), 229) * .96
    flat(f, s, idx[fri - 1:], low); a = longhold.new()
    play(f, idx[230:fri], a); assert a["stocks"][0]["qty"] and not a["stocks"][0]["todo"]    # 목요일 종가로는 팔지 않음
    play(f, [idx[fri]], a); assert a["stocks"][0]["todo"] == "매도" and a["stocks"][0]["qty"]
    play(f, [idx[fri + 1]], a); p = a["stocks"][0]; assert not p["qty"] and a["log"][-1]["t"] == idx[fri + 1]
    flat(f, s, idx[fri + 4:], base * 1.1)
    play(f, idx[fri + 2:fri + 6], a); assert a["stocks"][0]["todo"] == "매수" and not a["stocks"][0]["qty"]
    before = a["stocks"][0]["cash"]; play(f, [idx[fri + 6]], a); p = a["stocks"][0]
    assert p["qty"] * K.paid(p["entry"]) == pytest.approx(before) and K.net(p["stop"]) == pytest.approx(K.paid(p["entry"]) * .8)
    assert [x["act"] for x in a["log"] if x["sym"] == s] == ["매수", "매도", "다시 매수"]


def test_no_rebuy_before_it_has_been_under_the_line():
    idx, f = data(300); f["000007"].loc[idx[232], "Low"] = 1000.0
    assert not play(f, idx[230:260])["stocks"][0]["qty"]


def test_week_end_knows_holidays():
    c = json.loads(json.dumps(CFG)); c["휴장일"]["KR"] = ["2027-01-08"]
    assert longhold.week_end(c, "2027-01-07") and not longhold.week_end(c, "2027-01-06") and longhold.week_end(CFG, "2027-01-15")


def test_price_dividend_split():
    idx, f = data(); s = f["000007"]; e0 = s.loc[idx[230], "Close"]
    flat(f, "000007", idx[231:], 1.1 * e0); s.loc[idx[232], "Dividends"] = 100.0
    flat(f, "000007", idx[233:], .55 * e0); s.loc[idx[233], "Stock Splits"] = 2.0
    a = play(f, idx[230:235]); p = a["stocks"][0]; q = p["qty"] / 2
    assert q == pytest.approx(4e6 / K.paid(e0 * (1 + K.slip)))
    assert longhold.value(K, p) == pytest.approx(q * K.net(1.1 * e0) + q * 100 * (1 - K.div_tax))
    assert not any(x["act"] != "매수" for x in a["log"])             # 액면분할을 폭락으로 착각하지 않음


def test_missing_price_keeps_last_and_old_state_continues():
    idx, f = data(); f["000007"] = f["000007"].drop(idx[232]); f["069500"] = f["069500"]
    old = {"start": 20_000_000, "since": None, "stocks": [], "bench": None, "equity": []}
    a = play(f, idx[5:7], old); assert a["since"] is None
    play(f, idx[230:234], a); assert len(a["equity"]) == 4 and all(p["qty"] for p in a["stocks"])


def test_crash_alarm_delays_first_buy_only():
    idx, f = data(); c = f["069500"].loc[idx[228], "Close"]
    f["069500"].loc[idx[229]:, ["Open", "High", "Low", "Close"]] = c * .9
    a = play(f, [idx[230]]); assert a["since"] is None and "폭락 경보" in a["wait"]
    f["069500"].loc[idx[229], ["Open", "High", "Low", "Close"]] = c; a = play(f, idx[230:235])
    assert a["since"] == idx[230] and all(p["qty"] for p in a["stocks"])


def test_four_books_do_not_change(fake, monkeypatch):
    """장기 계좌가 있든 없든 네 방식의 기록은 한 글자도 달라지지 않아야 함."""
    go(monkeypatch, DAYS); a = json.loads(bot.STATE.read_text()); bot.STATE.unlink()
    monkeypatch.setattr(longhold, "process", lambda *x: None)
    go(monkeypatch, DAYS); b = json.loads(bot.STATE.read_text())
    assert len(a["long"]["equity"]) > 50 and not b["long"]["equity"]
    [x.pop(k) for x in (a, b) for k in ("long", "compare")]; assert a == b


def test_starts_midway_from_old_state(fake, monkeypatch):
    """지금 저장소처럼 장기 계좌가 없던 기록에서 이어서 시작."""
    go(monkeypatch, DAYS[:20]); s = json.loads(bot.STATE.read_text()); s.pop("long"); bot.STATE.write_text(json.dumps(s))
    go(monkeypatch, DAYS[20:23]); s = json.loads(bot.STATE.read_text())
    assert s["long"]["since"] == DAYS[20] and len(s["long"]["equity"]) == 3
    v = json.loads(bot.VIEW.read_text())["long"]; assert len(v["rows"]) == 5 and v["days"] == 3
    assert "국내 장기투자 (네 방식과 별도)" in bot.REPORT.read_text()
    go(monkeypatch, [DAYS[22]]); assert json.loads(bot.STATE.read_text())["long"] == s["long"]


def test_dropped_out_stock_is_still_priced(fake, monkeypatch):
    """시총 순위에서 빠졌고 AI 기록 파일이 없어도, 장기 보유 종목의 시세는 계속 받아야 함."""
    go(monkeypatch, DAYS[:3]); s = json.loads(bot.STATE.read_text()); s["long"]["stocks"][0]["sym"] = "999999"; bot.STATE.write_text(json.dumps(s))
    (bot.STATE.parent / "ai.json").unlink(missing_ok=True); asked = set(); real = bot.load_daily
    monkeypatch.setattr(bot, "load_daily", lambda t, *a: (asked.update(t), real(t, *a))[1])
    go(monkeypatch, [DAYS[3]]); assert "999999" in asked
