import json
import numpy as np, pandas as pd, pytest
import bot, engine, wall, whatif
from strategies import Bars
from test_bot import CFG, fake, walk

def books(g=1.2, net=100., price_ok=True):
    y = lambda k, q=1: {"rev": 1000 * k / q, "gross": 600 * k / q, "op": 300 * k / q, "net": net * k / q, "fcf": net * k / q, "rnd": 100 * k / q,
                        "equity": 400 * k, "debt": 50, "cur": 500, "due": 200, "shares": 100.}
    return {"annual": {f"{2021 + i}-12-31": y(g ** i) for i in range(4)},
            "quarterly": {d: y(g ** (3 + i / 4), 4) for i, d in enumerate(["2024-09-30", "2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30"])}}

def bars(closes, start="2025-10-01", **k):
    c = np.array(closes, float); i = [str(x.date()) for x in pd.bdate_range(start, periods=len(c))]
    return Bars(pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1., "Dividends": 0., "Stock Splits": 0.}, index=i).assign(**k))

def test_reports_are_used_only_after_publication():
    f = books(); assert [y["end"] for y in wall.known(f, "2025-03-30")] == ["2021-12-31", "2022-12-31", "2023-12-31"]
    assert wall.known(f, "2025-03-31")[-1]["end"] == "2024-12-31" and wall.known(f, "2025-11-28")[-1]["end"] == "2025-06-30"
    ttm = wall.known(f, "2025-11-29")[-1]; assert ttm["end"] == "2025-09-30" and ttm["yoy"] == pytest.approx(.2, abs=.01)
    assert ttm["net"] == pytest.approx(sum(f["quarterly"][d]["net"] for d in ("2024-12-31", "2025-03-31", "2025-06-30", "2025-09-30")))

def test_votes_follow_price_and_quality():
    cheap, dear, bad = wall.judge(books(), "2025-12-01", 10), wall.judge(books(), "2025-12-01", 500), wall.judge(books(.7, -50), "2025-12-01", 500)
    assert cheap["score"] == 1 and dear["score"] < cheap["score"] and bad["score"] <= -wall.AGREE and 1 not in (dear["votes"]["graham"], dear["votes"]["buffett"], dear["votes"]["munger"])
    assert wall.judge(None, "2025-12-01", 10) is None and wall.judge(books(), "2021-01-01", 10) is None and wall.judge(books(), "2025-12-01", .01) is None

def test_missing_numbers_mean_abstain():
    f = books()
    for part in f.values():
        for y in part.values():
            for k in ("gross", "op", "cur", "due", "rnd"): y.pop(k)
    v = wall.judge(f, "2025-12-01", 10)["votes"]; assert v["wood"] is None and v["munger"] is None and v["buffett"] is not None

def play(px, get, days=60, live=True):
    data = {"A": px, "B": bars([50] * days), "069500": bars([100] * days)}; a = wall.new()
    for d in data["069500"].idx: wall.process(a, CFG, "KR", d, data, ["A", "B"], 1., get, live)
    return a

def test_buys_next_open_once_a_month_and_money_adds_up():
    asked = []; get = lambda s, m: asked.append(s) or (books() if s == "A" else books(.7, -50))
    a = play(bars([10] * 60), get); p, = a["positions"]
    assert p["sym"] == "A" and p["date"] == "2025-10-02" and p["cost"] == pytest.approx(2e6) and asked.count("A") == 3
    k = engine.Costs(CFG, "KR"); assert wall.value(a, CFG) == pytest.approx(2e7 - 2e6 + p["qty"] * k.net(10)) and wall.value(a, CFG) < 2e7

def test_stop_loses_twenty_percent_after_costs():
    a = play(bars([10] * 20 + list(np.linspace(10, 5, 40))), lambda s, m: books() if s == "A" else books(.7, -50))
    assert a["trades"][0]["pct"] < -20 and a["trades"][0]["pct"] > -23 and sum(a["cash"].values()) + sum(p["cost"] for p in a["positions"]) == pytest.approx(2e7 + sum(t["pnl"] for t in a["trades"]), abs=2)

def test_sells_when_votes_turn():
    seen = []
    def get(s, m): seen.append(s); return books(.7, -50) if s == "B" or seen.count("A") > 1 else books()
    t, = play(bars([10] * 60), get)["trades"]; assert "경계" in t["why"] and t["out"] == "2025-12-02"

def test_split_and_failed_download():
    f = lambda s, m: books() if s == "A" else books(.7, -50)
    s = np.zeros(60); s[10] = 2; live = play(bars([10] * 10 + [5] * 50, **{"Stock Splits": s}), f); p = live["positions"][0]
    assert p["qty"] * p["last"] == pytest.approx(2e6, rel=.01)
    a = play(bars([10] * 60), lambda *x: None); assert not a["month"] and not a["positions"] and wall.value(a, CFG) == 2e7

def cheap(s, m):
    f = books()
    for part in f.values():
        for y in part.values(): y["shares"] = .02 if m == "KR" else 3.
    return f

def test_inside_bot_without_touching_books(fake, monkeypatch):
    monkeypatch.setattr("sys.argv", ["bot.py"]); monkeypatch.setattr(wall.step, "__defaults__", (cheap,))
    (fake / "data.json").unlink(missing_ok=True); bot.main(); v = json.loads((fake / "data.json").read_text()); plain = json.loads((fake / "state.json").read_text())["books"]
    assert len(v["wall"]["table"]) > 40 and v["wall"]["orders"] and len(v["worst"]) == 8 and not [w for w in v["warnings"] if "위원회" in w or "미리" in w]
    assert "월가 5인" in (fake / "report.md").read_text()
    for n in ("state.json", "wall.json"): (fake / n).unlink()
    monkeypatch.setattr(wall, "step", lambda *a: 1 / 0); bot.main()
    assert json.loads((fake / "state.json").read_text())["books"] == plain and any("위원회" in w for w in json.loads((fake / "data.json").read_text())["warnings"])

def test_worst_day_and_replay():
    r = whatif.worst_day([("가", 1000, [("QLD", 100), ("A", 100)])])[0]; assert r["stock"] == 20 and [d["won"] for d in r["drops"]] == [-24, -45]
    b = Bars(walk(3)); p = b.c[-1]; o = whatif.replay(b, p, p * .97, p * 1.09); assert sum(o) == 100 and o == whatif.replay(b, p, p * .97, p * 1.09) and o[1] > o[0]
    assert whatif.replay(b, p, p * 1.1, p) is None
