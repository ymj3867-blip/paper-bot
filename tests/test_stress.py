"""실제 운영에서 생길 만한 사고를 일부러 일으켜 보는 시험."""
import json, sys, zlib
import numpy as np, pandas as pd, pytest
import test_bot as T
import bot, engine

def strict(path):
    def bad(x): raise ValueError("대시보드가 못 읽는 숫자: " + x)
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=bad)

@pytest.mark.parametrize("seed", range(2))
def test_messy_data(seed, monkeypatch, tmp_path):
    r = np.random.default_rng(seed); P = {}
    for n, p in (("STATE", "state.json"), ("VIEW", "data.json"), ("REPORT", "report.md")): monkeypatch.setattr(bot, n, tmp_path / p)
    monkeypatch.setattr(bot, "ROOT", tmp_path); (tmp_path / "docs").mkdir()
    (tmp_path / "config.json").write_text(json.dumps(T.CFG), encoding="utf-8")
    codes = list(bot.FALLBACK); today = [None]
    def hist(t, warn=None, **kw):
        if kw["interval"] == "5m":
            if r.random() < .3: return None
            i = zlib.crc32(t.encode()) % 1000
            d = T.m5_day(i)[0].df.copy(); return d[r.random(len(d)) > .05]      # 5분봉 구멍
        if t not in P:
            d = T.walk(zlib.crc32(t.encode()) + seed, 900, 1400 if t == "KRW=X" else 60000 if t.endswith("KS") else 300, "2023-06-01")
            if t == "KRW=X": d[["Open", "High", "Low", "Close"]] = 1400.
            else: d = d[r.random(len(d)) > .03]                                   # 거래정지·누락일
            d.index = pd.to_datetime(d.index); P[t] = d
        if t.endswith(".KS") and r.random() < .05: return None                    # 종목 하나가 아예 실패
        d = P[t]; late = "2026-08-05" <= today[0] <= "2026-08-10" and not t.endswith(".KS") and t != "KRW=X"
        return d[d.index <= ("2026-08-03" if late else today[0])].copy()          # 미국 시세만 며칠 늦음
    monkeypatch.setattr(bot, "history", hist)
    monkeypatch.setattr(bot, "kr_universe", lambda n, w: {c: bot.FALLBACK[c] for c in r.permutation(codes)[:24]})  # 순위 변동
    monkeypatch.setattr(sys, "argv", ["bot.py"])
    for d in pd.bdate_range("2026-08-03", periods=30).strftime("%Y-%m-%d"):
        today[0] = d; monkeypatch.setattr(bot, "closed_until", lambda now: {"KR": d, "US": d})
        bot.main()
    kr_days = [d for d, x in json.loads(bot.STATE.read_text(encoding="utf-8"))["runs"].items() if x.get("KR")]
    s, v = strict(bot.STATE), strict(bot.VIEW)
    for f in (tmp_path / "docs/bars").glob("*.json"): strict(f)
    for k, b in s["books"].items():
        ds = [x[0] for x in b["equity"]]; assert ds == sorted(set(ds)), "날짜 순서가 뒤섞임"
        spent = sum(p["cost"] - p["back"] for p in b["positions"])
        assert sum(b["cash"].values()) == pytest.approx(2e7 + sum(t["pnl"] for t in b["trades"]) - spent, abs=len(b["trades"]) + 2)
        assert min(b["cash"].values()) > -1
    g, p = v["progress"], v["plan"]
    assert g["days"] == len(kr_days) and len(p["week"]["days"]) == 5
    assert "nan" not in bot.REPORT.read_text(encoding="utf-8").lower()


def test_plan_calendar():
    import plan
    now = pd.Timestamp("2026-12-30 17:00")
    assert plan.plan_day(T.CFG, now) == "2027-01-04"                       # 연말 휴장 건너뜀
    assert plan.plan_day(T.CFG, pd.Timestamp("2027-01-05 07:30")) == "2027-01-05"
    assert plan.next_open(T.CFG, "US", "2027-01-15") == "2027-01-19"       # 마틴 루서 킹 데이
    assert engine.event_soon(T.CFG, "US", "2027-01-26") == "FOMC"
