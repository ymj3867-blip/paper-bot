import csv, gzip, sys
import pandas as pd, pytest
from test_bot import CFG, fake, m5_day, walk
import bot, record
from strategies import Bars


def go(mp, days):
    mp.setattr(sys, "argv", ["bot.py"])
    for d in days:
        mp.setattr(bot, "closed_until", lambda now, d=d: {"KR": d, "US": d})
        bot.main()

def read(p):
    return list(csv.DictReader(p.open(encoding="utf-8")))

DAYS = list(pd.bdate_range("2025-06-02", periods=60).strftime("%Y-%m-%d"))

def test_features_use_only_past():
    d = walk(3); full = Bars(d)
    for i in range(0, 690, 23):
        assert record.features(full, i) == record.features(Bars(d.iloc[:i + 1]), i)

def test_rsi_bounds():
    up = [float(x) for x in range(1, 40)]
    assert record.rsi(up) == 100 and record.rsi(up[::-1]) == 0 and record.rsi([5.0] * 30) == 50

def test_recording_never_changes_trading(fake, monkeypatch):
    go(monkeypatch, DAYS); a = bot.STATE.read_text(); bot.STATE.unlink()
    class Off(record.Recorder):
        def after(self, *a): pass
        def save(self, *a): return []
    monkeypatch.setattr(record, "Recorder", Off)
    go(monkeypatch, DAYS); assert bot.STATE.read_text() == a

def test_files(fake, monkeypatch):
    go(monkeypatch, DAYS); L = fake / "learn"
    rows = [r for p in sorted(L.glob("daily_*.csv")) for r in read(p)]
    keys = [(r["date"], r["sym"]) for r in rows]
    assert len(keys) == len(set(keys))
    last = [r for r in rows if r["date"] == DAYS[-1]]
    assert sum(r["mkt"] == "KR" for r in last) == 30 and sum(r["mkt"] == "US" for r in last) == 34
    assert sum(r["candidate"] == "1" for r in last if r["mkt"] == "KR") == 5
    sig = read(L / "signals.csv"); st = {r["status"] for r in sig}
    assert {"체결", "가격이 안 닿음"} <= st and all((r["fill"] != "") == (r["status"] == "체결") for r in sig)
    import json; books = json.loads(bot.STATE.read_text())["books"]
    done = sum(t["kind"] == "swing" for b in books.values() for t in b["trades"]) + sum(p["kind"] == "swing" for b in books.values() for p in b["positions"])
    assert done == sum(r["status"] == "체결" for r in sig)
    before = {p: p.read_bytes() for p in L.rglob("*.csv")}
    go(monkeypatch, [DAYS[-1]]); assert before == {p: p.read_bytes() for p in L.rglob("*.csv")}

def test_failure_does_not_stop_bot(fake, monkeypatch):
    monkeypatch.setattr(record, "features", lambda *a: 1 / 0)
    go(monkeypatch, DAYS[:3]); assert "학습용 기록" in bot.VIEW.read_text() and bot.STATE.exists()

def test_m5(tmp_path):
    m5 = {str(i): m5_day(i, 5) for i in range(3)}
    record.save_m5(tmp_path, {"0": m5["0"]}, "2026-08-06")
    assert len(list(tmp_path.iterdir())) == 4          # 안 끝난 날은 저장 안 함
    record.save_m5(tmp_path, m5, "2026-08-06")
    r = list(csv.DictReader(gzip.open(tmp_path / "2026-08-03.csv.gz", "rt")))
    assert len(r) == 77 * 3 and {x["sym"] for x in r} == {"0", "1", "2"}
