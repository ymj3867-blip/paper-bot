"""80:20 계좌: 지수 장기 80%와 스윙 20%를 함께 굴리는 가상 계좌. 실제 주문 기능은 없습니다.

- 장기 1,600만 원: KODEX 200과 VOO를 800만 원씩 다음 거래일 시가에 사서 팔지 않습니다. 배당은 세금을 떼고 같은 ETF를 더 삽니다.
- 스윙 400만 원: '호프먼 + 내 매도' 규칙 그대로(국내 2 : 미국 1). 단타는 하지 않습니다.
두 몫은 처음에 한 번만 나누고 다시 맞추지 않습니다.
"""
import copy
from engine import BOOKS, new_book, process_day, stats, total_equity
from trend import fees
from wall import BENCH, START, drop

INDEX, KEY, NAMES = 0.8, "hoffman_my", {"KR": "KODEX 200", "US": "VOO"}
LONG, SWING = round(START * INDEX), START - round(START * INDEX)


def swing_cfg(cfg):
    """스윙 몫만 굴리는 설정. 장기 보유분을 빼고 금액만 줄이고 나머지 규칙은 같습니다."""
    c = copy.deepcopy(cfg)
    a, kr, us = c["계좌"], cfg["계좌"]["국내_원"], cfg["계좌"]["미국_추세매매_원"]
    a["국내_원"], a["미국_추세매매_원"], a["미국_장기보유_원"] = SWING * kr / (kr + us), SWING * us / (kr + us), 0
    c["종목"]["미국_장기보유"] = []
    return c


def new(cfg):
    return {"v": 2, "start": START, "since": None, "last": {}, "equity": [], "log": [],
            "hold": {m: {"cash": LONG / 2, "qty": 0.0, "now": LONG / 2} for m in BENCH}, "book": new_book(swing_cfg(cfg))}


def process(acc, cfg, mkt, date, data, fx, pool, live=True):
    b, a = data.get(BENCH[mkt]), acc["hold"][mkt]
    i = b.pos.get(date) if b else None
    if i is None or date <= acc["last"].get(mkt, ""):
        return
    buy, _, tax = fees(cfg, mkt)
    row = b.df.iloc[i]
    split, div = float(row.get("Stock Splits", 0) or 0), float(row.get("Dividends", 0) or 0)
    if live and split > 0:
        a["qty"] *= split
    a["qty"] += a["qty"] * div * (1 - tax) / (b.c[i] * (1 + buy))
    if not a["qty"] and mkt in acc["last"]:
        a["qty"], a["cash"] = a["cash"] / (b.o[i] * (1 + buy) * fx), 0.0
        acc["log"].append({"t": date, "mkt": mkt, "price": float(b.o[i])})
    a["now"] = a["cash"] + a["qty"] * b.c[i] * fx
    process_day(acc["book"], BOOKS[KEY], swing_cfg(cfg), mkt, date, data, fx, pool, None, live)
    acc["book"]["feed"] = []
    acc["since"], acc["last"][mkt] = acc["since"] or date, date
    held = sum(x["now"] for x in acc["hold"].values())
    point = [date, round(held + total_equity(acc["book"])), round(held / INDEX)]
    if acc["equity"] and acc["equity"][-1][0] >= date:
        acc["equity"][-1][1:] = point[1:]
    else:
        acc["equity"].append(point)


def step(acc, cfg, data, fx, last, pool):
    if acc.get("v") != 2:  # 국내 주식에 환율이 섞였던 기록은 버리고 새로 시작
        acc = new(cfg)
    todo = []
    for m, sym in BENCH.items():
        days = [d for d in data[sym].idx if d <= last[m]] if sym in data else []
        after = acc["last"].get(m)
        todo += [(d, m) for d in (days[-1:] if after is None else [d for d in days if d > after])]
    for d, m in sorted(todo):
        process(acc, cfg, m, d, data, fx(d) if m == "US" else 1.0, pool)
    return acc


def view(acc, names):
    e, book = acc["equity"], acc["book"]
    now, bench = e[-1][1:] if e else (acc["start"],) * 2
    pct, name = lambda v, s: round((v / s - 1) * 100, 2), lambda s: names.get(s, s)
    held, swing = sum(a["now"] for a in acc["hold"].values()), total_equity(book)
    s = stats(book, SWING)
    rows = [{"name": name(p["sym"]), "mkt": p["mkt"], "date": p["date"], "entry": p["entry"], "stop": p["stop"], "target": p["target"],
             "pnl": round(p["back"] + p["qty"] * p["last"] * p["fx"] - p["cost"])} for p in book["positions"]]
    return {"start": acc["start"], "since": acc["since"], "days": len(e), "now": now, "ret": pct(now, acc["start"]), "bench_ret": pct(bench, acc["start"]),
            "mdd": drop(acc["start"], [x[1] for x in e]), "stock": round(sum(a["now"] for a in acc["hold"].values() if a["qty"]) + sum(p["qty"] * p["last"] * p["fx"] for p in book["positions"])),
            "long": {"now": round(held), "ret": pct(held, LONG), "rows": [{"name": NAMES[m], "now": round(a["now"]), "ret": pct(a["now"], LONG / 2), "on": bool(a["qty"])} for m, a in acc["hold"].items()]},
            "swing": {"now": round(swing), "ret": pct(swing, SWING), "trades": s["trades"], "win": s["win"], "rows": rows,
                      "orders": [{"name": name(q["sym"]), "mkt": q["mkt"], "entry": q["entry"], "stop": q["stop"]} for q in book["pendings"]],
                      "log": [{"name": name(t["sym"]), "in": t["in"], "out": t["out"], "pct": round(float(t["pct"]), 2), "pnl": t["pnl"], "why": t["reason"]} for t in book["trades"][-30:][::-1]]},
            "equity": [x[:2] for x in e], "bench": [[x[0], x[2]] for x in e]}


def markdown(v):
    md = ["### 80:20 계좌 (지수 장기 80 + 스윙 20, 가상)", ""]
    if not v["since"]:
        return md + ["- 다음 거래일부터 시작합니다"]
    a, s = v["long"], v["swing"]
    return md + [f"**{v['now']:,}원** ({v['ret']:+.2f}%) · 전부 지수였다면 {v['bench_ret']:+.2f}% · 최대 하락 {v['mdd']:.2f}%", "",
                 f"- 지수 장기: {a['now']:,}원 ({a['ret']:+.2f}%)", f"- 스윙: {s['now']:,}원 ({s['ret']:+.2f}%) · 끝난 거래 {s['trades']}번",
                 *(f"- 스윙 보유 {r['name']}: {r['pnl']:+,}원" for r in s["rows"]), *(f"- 스윙 매수 대기 {o['name']}" for o in s["orders"])]
