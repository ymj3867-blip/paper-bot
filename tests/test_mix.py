import json
import numpy as np, pandas as pd, pytest
import bot, engine, mix
from strategies import Bars
from test_bot import CFG, fake

def bars(c, **k):
    c = np.array(c, float); i = [str(x.date()) for x in pd.bdate_range("2024-01-01", periods=len(c))]
    return Bars(pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * .985, "Close": c, "Volume": 1e6, "Dividends": 0., "Stock Splits": 0.}, index=i).assign(**k))

def play(D, pool=(), n=None):
    a = mix.new(CFG)
    for d in D["069500"].idx[:n]:
        for m in ("KR", "US"): mix.process(a, CFG, m, d, D, 1., list(pool))
    return a

def test_split_is_80_20_and_index_is_never_sold():
    a = mix.new(CFG); c = a["book"]["cash"]; assert sum(c.values()) == pytest.approx(4e6) and c["KR"] == pytest.approx(2 * c["US"]) and not c["CORE"]
    a = play({"069500": bars([100, 100, 50, 200]), "VOO": bars([10, 10, 5, 20])}); assert len(a["log"]) == 2 and a["log"][0]["t"] == "2024-01-02"
    assert a["equity"][0][1:] == [20_000_000] * 2 and a["equity"][2][1] == pytest.approx(1.2e7, rel=.002) and a["equity"][3][1] == pytest.approx(3.6e7, rel=.002) and a["equity"][3][2] == pytest.approx(4e7, rel=.002)

def test_split_and_dividend():
    s, d = np.zeros(6), np.zeros(6); s[3], d[4] = 2, 5
    a = play({"069500": bars([100, 100, 100, 50, 50, 50], **{"Stock Splits": s, "Dividends": d}), "VOO": bars([10] * 6)})
    assert a["hold"]["KR"]["now"] == pytest.approx(8e6 * (1 + .1 * (1 - CFG["비용"]["국내_배당세"])), rel=.002)

def test_swing_is_the_same_rule_only_smaller():
    def P(s):
        r = np.random.default_rng(s); c = 100 * np.cumprod(1 + r.normal(.002, .02, 500)); o = np.r_[100, c[:-1]] * (1 + r.normal(0, .004, 500))
        return bars(c, Open=o, High=np.maximum(o, c) * (1 + abs(r.normal(0, .012, 500))), Low=np.minimum(o, c) * (1 - abs(r.normal(0, .012, 500))), Volume=1e6 * (s + 1))
    D = {"069500": P(0), "VOO": P(1), "QLD": P(2), **{f"S{i}": P(10 + i) for i in range(6)}}; pool = [f"S{i}" for i in range(6)]
    a = play(D, pool); full = engine.new_book(CFG); c = json.loads(json.dumps(CFG)); c["종목"]["미국_장기보유"] = []; full["cash"]["CORE"] = 0
    for d in D["069500"].idx:
        for m in ("KR", "US"): engine.process_day(full, engine.BOOKS["hoffman_my"], c, m, d, D, 1., pool, None)
    x, y = a["book"]["trades"], full["trades"]; assert len(x) > 5 and [(t["sym"], t["in"], t["out"]) for t in x] == [(t["sym"], t["in"], t["out"]) for t in y]
    assert sum(t["pnl"] for t in x) == pytest.approx(sum(t["pnl"] for t in y) * 4 / 15, abs=len(x) * 2)
    assert play(D, pool, 300)["equity"] == a["equity"][:300]

def test_inside_bot_and_failure_is_isolated(fake, monkeypatch):
    monkeypatch.setattr("sys.argv", ["bot.py"]); bot.main(); v = json.loads((fake / "data.json").read_text()); s = json.loads((fake / "state.json").read_text())
    assert v["mix"]["now"] == 20_000_000 and "80:20 계좌" in (fake / "report.md").read_text() and not [w for w in v["warnings"] if "80:20" in w]
    (fake / "state.json").unlink(); monkeypatch.setattr(mix, "process", lambda *a, **k: 1 / 0); bot.main()
    assert json.loads((fake / "state.json").read_text())["books"] == s["books"] and any("80:20" in w for w in json.loads((fake / "data.json").read_text())["warnings"])
