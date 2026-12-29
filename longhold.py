"""국내 장기투자 계좌. 네 방식과 돈도 기록도 완전히 따로입니다.

사기: 코스피 시가총액 상위 30개 중 200일선 위에 있는 종목만 놓고, 최근 20일 거래가 활발한 5개를 같은 금액으로.
비상 매도: 비용까지 넣어 20% 손실이 되는 가격에 닿으면 바로 전부 매도.
추세 매도: 그 주 마지막 거래일 종가가 200일선보다 3% 넘게 아래면 다음 거래일 시가에 전부 매도.
다시 사기: 200일선 아래로 내려간 적이 있는 종목의 주말 종가가 다시 위로 올라오면 다음 거래일 시가에.
폭락 경보(crash.py) 중에는 처음 사기와 다시 사기를 경보가 꺼질 때까지 미룹니다. 파는 규칙은 그대로입니다.
비교 기준: 같은 5종목을 끝까지 안 파는 계좌, 같은 날 같은 돈으로 산 코스피200 ETF.
"""
import copy
from datetime import date as Day, timedelta
import crash
from engine import Costs, leaders

MONEY, COUNT, BENCH = 20_000_000, 5, "069500"
LINE, BELOW, MAX_LOSS = 200, 0.03, 0.20


def new():
    return {"start": MONEY, "since": None, "stocks": [], "hold": [], "bench": None, "equity": [], "log": [], "wait": None}


def average(b, i):
    """i번째 날까지의 200일 평균. 자료가 모자라면 None."""
    return float(b.c[i - LINE + 1:i + 1].mean()) if i >= LINE - 1 else None


def week_end(cfg, date):
    """그 주의 마지막 거래일인지. 주말과 휴장일은 미리 알 수 있는 정보입니다."""
    d = n = Day.fromisoformat(date)
    while n == d or n.weekday() > 4 or str(n) in cfg.get("휴장일", {}).get("KR", []):
        n += timedelta(days=1)
    return n.isocalendar()[:2] != d.isocalendar()[:2]


def enter(k, p, price, date):
    """현금으로 사고, 사는 순간 빠질 가격까지 정합니다."""
    entry = price * (1 + k.slip)
    p.update(date=date, entry=entry, last=price, qty=p["cash"] / k.paid(entry), cash=0.0, under=False, todo=None,
             stop=k.price_for(k.paid(entry) * (1 - MAX_LOSS)))


def leave(k, p, price):
    p["cash"] += p["qty"] * k.net(price)
    p.update(qty=0.0, todo=None)


def slot(k, sym, price, money, date, why):
    p = {"sym": sym, "cost": money, "cash": money, "div": 0.0, "why": why}
    enter(k, p, price, date)
    return p


def update(k, p, b, i):
    """액면분할, 배당, 종가."""
    row = b.df.iloc[i]
    split = float(row.get("Stock Splits", 0) or 0)
    if split > 0:
        p["qty"] *= split
        p["entry"] /= split
        p["stop"] /= split
    p["div"] += p["qty"] * float(row.get("Dividends", 0) or 0) * (1 - k.div_tax)
    p["last"] = b.c[i]


def guard(k, cfg, p, b, i, date, log, calm=True):
    """위험하면 빠지기. 주말 신호는 다음 거래일 시가에, 비상 매도는 닿는 즉시 처리합니다."""
    def note(act, price, why):
        log.append({"t": date, "sym": p["sym"], "act": act, "price": price, "why": why})
    if p["todo"] == "매도":
        leave(k, p, b.o[i])
        p["under"] = True
        note("매도", b.o[i], "주말 종가가 200일선보다 3% 넘게 아래")
    elif p["todo"] == "매수" and calm:
        enter(k, p, b.o[i], date)
        note("다시 매수", b.o[i], "주말 종가가 200일선 위로 올라옴")
    if p["qty"] and b.l[i] <= p["stop"]:
        price = min(b.o[i], p["stop"])
        leave(k, p, price)
        note("비상 매도", price, "비용까지 넣은 손실이 20%에 닿음")
    line = average(b, i)
    if line and week_end(cfg, date):
        if p["qty"]:
            p["todo"] = "매도" if b.c[i] < line * (1 - BELOW) else None
        elif b.c[i] <= line:
            p["under"], p["todo"] = True, None
        elif p["under"]:
            p["todo"] = "매수"


def value(k, p):
    """지금 전부 팔면 손에 남는 돈(받은 배당 포함)."""
    return p["qty"] * k.net(p["last"]) + p["cash"] + p["div"]


def ready(data, pool, date):
    """전날 종가가 200일선 위에 있는 종목만. 산 날의 가격은 고르는 데 쓰지 않습니다."""
    out = []
    for s in pool:
        i = data[s].pos.get(date)
        line = average(data[s], i - 1) if i else None
        if line and data[s].c[i - 1] > line:
            out.append(s)
    return out


def process(acc, cfg, date, data, pool):
    k, calm = Costs(cfg, "KR"), crash.scale(data, "KR", date) == 1
    for key, v in new().items():  # 이전 버전 기록에서 이어질 때
        acc.setdefault(key, v)
    if acc["since"] is None and not calm:
        acc["wait"] = f"{date} 기준으로 폭락 경보 중이라 사지 않고 기다립니다."
        return
    if acc["since"] is None:
        fit, etf = ready(data, pool, date), data.get(BENCH)
        pick = leaders(data, fit, date, COUNT)
        if len(pick) < COUNT or etf is None or date not in etf.pos:
            acc["wait"] = f"{date} 기준으로 200일선 위에 있는 종목이 {len(pick)}개뿐이라 사지 않고 기다립니다. 5개가 되면 삽니다."
            return
        for n, s in enumerate(pick, 1):
            b = data[s]
            i = b.pos[date]
            amount, gap = (b.c[i - 20:i] * b.v[i - 20:i]).mean() / 1e8, (b.c[i - 1] / average(b, i - 1) - 1) * 100
            why = f"200일선보다 {gap:.1f}% 위, 최근 20일 거래 활발한 순위 {n}위 (하루 평균 거래대금 {amount:,.0f}억 원)"
            acc["stocks"].append(slot(k, s, b.c[i], MONEY / COUNT, date, why))
            acc["log"].append({"t": date, "sym": s, "act": "매수", "price": b.c[i], "why": why})
        acc["hold"] = copy.deepcopy(acc["stocks"])
        acc["bench"] = slot(k, BENCH, etf.c[etf.pos[date]], MONEY, date, "비교 기준")
        acc["since"], acc["wait"] = date, None
    else:
        for p in [*acc["stocks"], *acc["hold"], acc["bench"]]:
            b = data.get(p["sym"])
            i = b.pos.get(date) if b else None
            if i is None:  # 거래정지 등으로 시세가 없으면 마지막 가격 유지
                continue
            update(k, p, b, i)
            if any(p is x for x in acc["stocks"]):
                guard(k, cfg, p, b, i, date, acc["log"], calm)
    acc["equity"].append([date, *(round(sum(value(k, p) for p in g)) for g in (acc["stocks"], [acc["bench"]], acc["hold"]))])


def drop(start, values):
    peak, worst = start, 0.0
    for v in values:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return round(worst * 100, 2)


def view(acc, names, cfg):
    k, e, start = Costs(cfg, "KR"), acc["equity"], acc["start"]
    now, bench, hold = e[-1][1:] if e else (start,) * 3
    pct = lambda v: round((v / start - 1) * 100, 2)
    rows = []
    for p in acc["stocks"]:
        gain = value(k, p) - p["cost"]
        rows.append({"sym": p["sym"], "name": names.get(p["sym"], p["sym"]), "date": p["date"], "entry": round(p["entry"]),
                     "stop": round(p["stop"]), "last": p["last"], "out": not p["qty"], "div": round(p["div"]), "pnl": round(gain),
                     "pct": round(gain / p["cost"] * 100, 2), "R": round(gain / (p["cost"] * MAX_LOSS), 2), "why": p["why"]})
    return {"name": "국내 장기투자", "start": start, "since": acc["since"], "wait": acc.get("wait"), "days": len(e), "now": now,
            "ret": pct(now), "bench_ret": pct(bench), "hold_ret": pct(hold),
            "mdd": drop(start, [x[1] for x in e]), "hold_mdd": drop(start, [x[3] for x in e]),
            "rows": sorted(rows, key=lambda r: -r["pnl"]), "equity": [[x[0], x[1]] for x in e],
            "bench": [[x[0], x[2]] for x in e], "hold": [[x[0], x[3]] for x in e],
            "log": [{**x, "name": names.get(x["sym"], x["sym"])} for x in reversed(acc.get("log", []))]}


def markdown(v):
    md = ["", "### 국내 장기투자 (네 방식과 별도)", ""]
    if not v["since"]:
        return md + ["- " + (v["wait"] or "다음 국내 거래일 종가에 5종목을 삽니다")]
    md += [f"**{v['now']:,}원** ({v['ret']:+.2f}%) · 안 팔았다면 {v['hold_ret']:+.2f}% · 코스피200 ETF였다면 {v['bench_ret']:+.2f}%", "",
           f"최대 하락 {v['mdd']:.2f}% (안 팔았다면 {v['hold_mdd']:.2f}%)", "",
           "| 종목 | 상태 | 손익 | 수익률 | 손익비 | 비상 매도 가격 |", "|---|---|---:|---:|---:|---:|"]
    md += [f"| {r['name']} | {'현금 대기' if r['out'] else '보유'} | {r['pnl']:+,}원 | {r['pct']:+.2f}% | {r['R']:+.2f} | "
           f"{'-' if r['out'] else format(r['stop'], ',') + '원'} |" for r in v["rows"]]
    recent = [x for x in v["log"] if x["t"] == v["equity"][-1][0]]
    return md + ([""] + [f"- **{x['act']}** {x['name']} · {x['t']} · {x['price']:,.0f}원  \n  근거: {x['why']}" for x in recent] if recent else [])
