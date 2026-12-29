"""지수 추세 계좌: 지수 ETF만 사고파는 가상 계좌. 실제 주문 기능은 없습니다.

네 방식은 급락에는 강하지만 현금이 많아 호황을 놓칩니다. 그 약점을 채울 수 있는지 나란히 비교합니다.
국내 1,000만 원은 KODEX 200, 미국 1,000만 원은 VOO. 시장마다 따로 판단합니다.

- 그 주 마지막 거래일 종가가 200일 평균선 위면 다음 거래일 시가에 전부 매수
- 200일선보다 3% 넘게 아래면 다음 거래일 시가에 전부 매도
- 그 사이면 하던 대로
처음에는 200일선 위에 있을 때만 다음 거래일에 삽니다.
"""
from datetime import date as Day, timedelta
import numpy as np
from engine import Costs
from wall import BENCH, START, drop

LINE, BAND = 200, 0.03


def week_end(cfg, mkt, date):
    """그 주의 마지막 거래일인지. 주말과 휴장일은 미리 알 수 있는 정보입니다."""
    d = n = Day.fromisoformat(date)
    while n == d or n.weekday() > 4 or str(n) in cfg.get("휴장일", {}).get(mkt, []):
        n += timedelta(days=1)
    return n.isocalendar()[:2] != d.isocalendar()[:2]


def signal(closes, now):
    """종가까지만 보고 다음에 들고 있을지."""
    c = np.asarray(closes, float)
    if len(c) < LINE:
        return now
    line = c[-LINE:].mean()
    return True if c[-1] > line else False if c[-1] < line * (1 - BAND) else now


def new():
    return {"v": 2, "start": START, "since": None, "last": {}, "equity": [], "log": [],
            "m": {m: {"cash": START / 2, "qty": 0.0, "want": False, "gap": None, "hold": 0.0} for m in BENCH}}


def fees(cfg, mkt):
    """ETF는 국내 거래세가 없습니다."""
    k = Costs(cfg, mkt)
    return k.slip + k.buy_fee, k.slip + (cfg["비용"]["국내_수수료"] if mkt == "KR" else k.sell_fee), k.div_tax


def process(acc, cfg, mkt, date, data, fx, live=True):
    b, a = data.get(BENCH[mkt]), acc["m"][mkt]
    i = b.pos.get(date) if b else None
    if i is None or date <= acc["last"].get(mkt, ""):
        return
    buy, sell, tax = fees(cfg, mkt)
    row = b.df.iloc[i]
    split, div = float(row.get("Stock Splits", 0) or 0), float(row.get("Dividends", 0) or 0)
    if live and split > 0:
        a["qty"], a["hold"] = a["qty"] * split, a["hold"] * split
    a["cash"] += a["qty"] * div * fx * (1 - tax)
    a["hold"] *= 1 + div * (1 - tax) / b.c[i]
    if a["want"] and not a["qty"]:
        a["qty"], a["cash"] = a["cash"] / (b.o[i] * (1 + buy) * fx), 0.0
        acc["log"].append({"t": date, "mkt": mkt, "act": "매수", "price": float(b.o[i]), "why": "지수가 200일선 위"})
    elif not a["want"] and a["qty"]:
        a["cash"] += a["qty"] * b.o[i] * (1 - sell) * fx
        a["qty"] = 0.0
        acc["log"].append({"t": date, "mkt": mkt, "act": "매도", "price": float(b.o[i]), "why": "주말 종가가 200일선보다 3% 넘게 아래"})
    if not a["hold"]:
        a["hold"] = START / 2 / (b.c[i] * (1 + buy) * fx)
    if week_end(cfg, mkt, date) or mkt not in acc["last"]:
        a["want"] = signal(b.c[:i + 1], a["want"])
    if i + 1 >= LINE:
        a["gap"] = round((b.c[i] / float(np.mean(b.c[i + 1 - LINE:i + 1])) - 1) * 100, 1)
    a["now"], a["held"] = a["cash"] + a["qty"] * b.c[i] * fx, a["hold"] * b.c[i] * fx
    acc["since"], acc["last"][mkt] = acc["since"] or date, date
    point = [date, *(round(sum(x.get(k, START / 2) for x in acc["m"].values())) for k in ("now", "held"))]
    if acc["equity"] and acc["equity"][-1][0] >= date:
        acc["equity"][-1][1:] = point[1:]
    else:
        acc["equity"].append(point)


def step(acc, cfg, data, fx, last):
    if acc.get("v") != 2:  # 국내 주식에 환율이 섞였던 기록은 버리고 새로 시작
        acc = new()
    todo = []
    for m, sym in BENCH.items():
        days = [d for d in data[sym].idx if d <= last[m]] if sym in data else []
        after = acc["last"].get(m)
        todo += [(d, m) for d in (days[-1:] if after is None else [d for d in days if d > after])]
    for d, m in sorted(todo):
        process(acc, cfg, m, d, data, fx(d) if m == "US" else 1.0)
    return acc


def view(acc):
    e, pct = acc["equity"], lambda v: round((v / acc["start"] - 1) * 100, 2)
    now, hold = e[-1][1:] if e else (acc["start"],) * 2
    say = lambda a: ("보유 중" if a["qty"] else "현금") + ("" if a["want"] == bool(a["qty"]) else " · 다음 거래일 시가에 " + ("매수" if a["want"] else "매도"))
    return {"start": acc["start"], "since": acc["since"], "days": len(e), "now": now, "ret": pct(now), "bench_ret": pct(hold),
            "stock": round(sum(a["now"] for a in acc["m"].values() if a["qty"])) if e else 0,
            "mdd": drop(acc["start"], [x[1] for x in e]), "bench_mdd": drop(acc["start"], [x[2] for x in e]),
            "rows": [{"mkt": m, "name": {"KR": "국내 · KODEX 200", "US": "미국 · VOO"}[m], "say": say(a), "gap": a["gap"],
                      "now": round(a.get("now", acc["start"] / 2))} for m, a in acc["m"].items()],
            "equity": [x[:2] for x in e], "bench": [[x[0], x[2]] for x in e], "log": acc["log"][-60:][::-1]}


def markdown(v):
    md = ["### 지수 추세 계좌 (가상, 지수 ETF만)", ""]
    if not v["since"]:
        return md + ["- 다음 거래일부터 시작합니다"]
    md += [f"**{v['now']:,}원** ({v['ret']:+.2f}%) · 계속 들고 있었다면 {v['bench_ret']:+.2f}% · 최대 하락 {v['mdd']:.2f}% (계속 보유 {v['bench_mdd']:.2f}%)", ""]
    return md + [f"- {r['name']}: {r['say']}" + ("" if r["gap"] is None else f" · 200일선보다 {r['gap']:+.1f}%") for r in v["rows"]]
