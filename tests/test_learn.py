import json
import numpy as np, pandas as pd, pytest
from test_bot import CFG, fake
from test_record import go, DAYS
import bot, engine, learn, record

def panel(edge, days=160, syms=20, seed=0):
    """edge=True면 rsi14가 높은 종목이 실제로 더 오르게 만든 가짜 자료."""
    r = np.random.default_rng(seed); cal = pd.bdate_range("2026-01-01", periods=days).strftime("%Y-%m-%d"); rows = []
    for s in range(syms):
        c = 100.0; sig = 0
        for d in cal:
            c0 = c; c *= np.exp(r.normal(0.012 * sig if edge else 0, .012)); sig = .9 * sig + r.normal(0, .45)
            rows.append({**dict.fromkeys(record.DAILY), "date": d, "mkt": "KR", "sym": f"{s:06d}", "open": c0, "close": c,
                         "split": 0, "market_up": 1, **{f: r.normal() for f in learn.FEATURES[:12]}, "rsi14": sig})
    return pd.DataFrame(rows)

def test_ai_finds_real_edge_but_not_noise():
    f = lambda e, s: learn.walk_forward(learn.dataset(panel(e, seed=s), "KR", CFG, 5))
    good = f(True, 1); assert good["sure"] > 99 and good["ai"] > good["base"]
    assert sum(f(False, s)["sure"] >= 97.5 for s in range(8)) <= 2

def test_folds_never_overlap():
    n = 0
    for tr, te in learn.folds(200):
        assert max(tr) + learn.AI["hold"] < min(te); n += 1
    assert n > 5 and not list(learn.folds(70))

def test_label_is_next_open_to_fifth_close_and_survives_split():
    d = panel(False, 12, 1); d["open"] = np.arange(100., 112); d["close"] = d["open"] + .5
    f = 2 * CFG["비용"]["미끄러짐"] + 2 * CFG["비용"]["국내_수수료"] + CFG["비용"]["국내_매도세"]
    want = 105.5 / 101 - 1 - f
    assert learn.dataset(d, "KR", CFG, 5)["ret"].iloc[0] == pytest.approx(want)
    d.loc[3:, ["open", "close"]] /= 2; d.loc[3, "split"] = 2
    x = learn.dataset(d, "KR", CFG, 5)["ret"]; assert x.iloc[0] == pytest.approx(want) and x.iloc[-5:].isna().all()
    assert np.isnan(learn.dataset(d.drop(index=2), "KR", CFG, 5)["ret"].iloc[-1])

def test_journal(tmp_path):
    p = tmp_path / "j.jsonl"
    assert learn.journal(p, "d", "rules", {"a": 1}, "") and not learn.journal(p, "e", "rules", {"a": 1}, "")
    assert learn.journal(p, "f", "rules", {"a": 2}, "") and learn.journal(p, "g", "rules", {"a": 1}, "")
    p.write_text(p.read_text().replace('"a": 2', '"a": 3'))
    with pytest.raises(ValueError): learn.read_journal(p)

def test_needed():
    t = [{"kind": "swing", "in": f"d{i:09d}", "R": 1.0 if i % 2 else -1.0} for i in range(40)]
    assert 180 < learn.needed(t)["need"] < 210 and learn.needed(t[:5])["need"] is None

def test_ablation_direction():
    r = np.random.default_rng(0); cal = pd.bdate_range("2026-01-01", periods=90).strftime("%Y-%m-%d")
    hot = r.random(90) < .5
    d = pd.DataFrame({"date": cal, "sym": "A", "rsi14": np.where(hot, 80, 50), "market_up": 1, "vol_ratio20": 1.0})
    tr = [{"kind": "swing", "sym": "A", "in": cal[i + 1], "R": (-1.0 if hot[i] else 1.0) + r.normal(0, .5)} for i in range(89)]
    out = learn.ablation({k: {"trades": tr} for k in engine.BOOKS}, d)
    assert len(out) == 4 and all(x["filter"].startswith("RSI") and x["lo"] > 0 for x in out)

def test_in_daily_report(fake, monkeypatch):
    go(monkeypatch, DAYS); t = bot.REPORT.read_text()
    assert "학습 진행" in t and "계산하지 못했" not in t and "거래일" in t
    print(t[t.index("### 학습"):t.index("### 네")])
    assert len(learn.read_journal(fake / "learn/journal.jsonl")[0]) == 1

def test_learning_failure_keeps_bot_alive(fake, monkeypatch):
    monkeypatch.setattr(learn, "load", lambda *a: 1 / 0)
    go(monkeypatch, DAYS[:2]); assert "계산하지 못했" in bot.REPORT.read_text()

def test_ai_runs_inside_bot_when_enough_days(fake, monkeypatch):
    """120거래일이 쌓인 뒤 실제 보고서에 AI 시험 결과가 나오는지 (마지막 날만 진짜로 학습)."""
    days = list(pd.bdate_range("2025-06-02", periods=121).strftime("%Y-%m-%d"))
    real = learn.walk_forward
    monkeypatch.setattr(learn, "walk_forward", lambda *a: {"days": 0, "need": 0}); go(monkeypatch, days[:-1])
    monkeypatch.setattr(learn, "walk_forward", real); go(monkeypatch, days[-1:])
    t = bot.REPORT.read_text(); assert t.count("AI가 고른 종목") == 2 and "설정 2개" in t
    print(t[t.index("### 학습"):t.index("### 네")])
