"""월가 5인 위원회 가상 계좌. 실제 주문 기능은 없습니다.

버핏, 린치, 그레이엄, 멍거, 캐시 우드가 쓰던 기준을 숫자로 옮겨 매달 한 번 투표합니다.
본인들의 실제 의견이 아니고, 재무제표로 계산할 수 있는 기준만 씁니다(경영진·브랜드·혁신성 같은 판단은 빠짐).
기준값과 합의 방법은 공개 스킬 vishalmdi/ai-hedge-fund(MIT)를 참고했고, 숫자가 없는 부분은 직접 정했습니다.

매달 첫 거래일 종가 뒤에 심사하고 다음 거래일 시가에 사고팝니다.
사기: (매수 - 경계) / 투표한 사람이 0.3 이상인 종목 중 점수가 높은 순서로 시장마다 최대 5개, 종목당 계좌의 10%
팔기: 같은 값이 -0.3 이하로 바뀌거나, 비용까지 넣은 손실이 20%에 닿을 때
재무제표는 회계 기간이 끝나고 연간은 90일, 분기는 60일이 지난 뒤에만 씁니다.
"""
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date as Day, timedelta
import crash
from engine import Costs

START, SLOTS, AGREE, MAX_LOSS = 20_000_000, 5, 0.3, 0.20
BENCH, MONEY = {"KR": "069500", "US": "VOO"}, {"KR": "KRW", "US": "USD"}
WHO = {"buffett": "버핏", "lynch": "린치", "graham": "그레이엄", "munger": "멍거", "wood": "캐시 우드"}
SAY = {1: "매수", 0: "보유", -1: "경계", None: "기권"}
ITEMS = {"rev": "OperatingRevenue", "gross": "GrossProfit", "op": "OperatingIncome", "net": "NetIncome", "fcf": "FreeCashFlow",
         "rnd": "ResearchAndDevelopment", "equity": "StockholdersEquity", "debt": "TotalDebt", "cur": "CurrentAssets",
         "due": "CurrentLiabilities", "shares": "OrdinarySharesNumber"}
FLOW = ("rev", "gross", "op", "net", "fcf", "rnd")


# ---------- 재무제표 ----------
def fetch(sym, mkt):
    """야후 파이낸스의 연간 4년치와 분기 5개. 못 받으면 None."""
    t = sym + (".KS" if mkt == "KR" else "")
    kinds = ",".join(p + v for p in ("annual", "quarterly") for v in ITEMS.values())
    url = (f"https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{t}"
           f"?symbol={t}&type={kinds}&period1=1262304000&period2={int(time.time())}")
    for wait in (1, 3, 0):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                rows = json.load(r)["timeseries"]["result"]
            break
        except Exception:
            time.sleep(wait)
    else:
        return None
    back, out = {v: k for k, v in ITEMS.items()}, {"annual": {}, "quarterly": {}}
    for x in rows:
        kind = x["meta"]["type"][0]
        p = "annual" if kind.startswith("annual") else "quarterly"
        for v in x.get(kind) or []:
            if v and v.get("currencyCode") in (MONEY[mkt], None):
                out[p].setdefault(v["asOfDate"], {})[back[kind[len(p):]]] = float(v["reportedValue"]["raw"])
    return out


def known(f, date):
    """date에 이미 공개됐을 기간만 오래된 순서로. 최근 4개 분기를 합친 값이 더 새로우면 맨 뒤에 붙입니다."""
    old = lambda d, n: str(Day.fromisoformat(d) + timedelta(days=n)) <= date
    years = [{"end": d, **v} for d, v in sorted(f["annual"].items()) if old(d, 90) and "net" in v and v.get("equity")]
    q = [{"end": d, **v} for d, v in sorted(f["quarterly"].items()) if old(d, 60) and "net" in v]
    if len(q) >= 5 and years and q[-1]["end"] > years[-1]["end"]:
        gap = (Day.fromisoformat(q[-1]["end"]) - Day.fromisoformat(q[-5]["end"])).days
        yoy = growth([q[-5], q[-1]], "rev") if 350 <= gap <= 380 else None
    else:
        yoy = None
    if len(q) >= 4 and years and q[-1]["end"] > years[-1]["end"] and q[-1].get("equity"):
        four = q[-4:]
        gap = (Day.fromisoformat(four[-1]["end"]) - Day.fromisoformat(four[0]["end"])).days
        if 260 <= gap <= 290:
            now = {k: four[-1][k] for k in four[-1] if k not in FLOW}
            now |= {k: sum(x[k] for x in four) for k in FLOW if all(k in x for x in four)}
            years.append(now | {"yoy": yoy})
    return years


# ---------- 다섯 사람의 기준 ----------
def div(a, b):
    return None if a is None or not b or b < 0 else a / b


def yes(v, test):
    return None if v is None else bool(test(v))


def growth(ys, key):
    """연평균 증가율. 처음이 적자이거나 1년이 안 되면 계산하지 않습니다."""
    a, b = ys[0], ys[-1]
    n = (Day.fromisoformat(b["end"]) - Day.fromisoformat(a["end"])).days / 365.25
    if n < 0.9 or a.get(key, 0) <= 0 or key not in b:
        return None
    return max(b[key], 0) ** (1 / n) / a[key] ** (1 / n) - 1


def rates(ys, top, bottom):
    v = [div(y.get(top), y.get(bottom)) for y in ys]
    return v if v and all(x is not None for x in v) else []


def worth(ys):
    """버핏식 가치: 최근 3개 기간 평균 잉여현금흐름을 보수적으로 키워 연 10%로 할인하고 15%를 더 깎습니다."""
    cash = [y["fcf"] for y in ys[-3:] if "fcf" in y]
    if not cash:
        return None
    g = min(max(growth(ys, "net") or 0, -0.05), 0.15) * 0.7
    a, b, v, total = min(g, 0.08), min(g / 2, 0.04), sum(cash) / len(cash), 0.0
    for n in range(1, 11):
        v *= 1 + (a if n <= 5 else b)
        total += v / 1.1 ** n
    return (total + v * 1.025 / (0.10 - 0.025) / 1.1 ** 10) * 0.85


def panel(ys, price):
    """사람마다 [(기준, 충족 여부 또는 None)]. 첫 줄은 '이게 안 되면 매수하지 않는' 기준입니다."""
    y, cap = ys[-1], price * ys[-1]["shares"]
    roe, gm = rates(ys, "net", "equity"), rates(ys, "gross", "rev")
    debt, current = div(y.get("debt"), y["equity"]), div(y.get("cur"), y.get("due"))
    earn, per = growth(ys, "net"), div(cap, y["net"])
    fresh = "yoy" in y                                  # 최근 분기가 있으면 1년 전 같은 분기와 비교
    sales = y["yoy"] if fresh else growth(ys[-2:], "rev")
    peg = div(per, earn * 100) if earn and per else None
    pbr = cap / y["equity"] if y["equity"] > 0 else None
    nets = [x["net"] for x in ys]
    up = all(b > a for a, b in zip(nets, nets[1:])) if len(nets) > 1 else None
    roic = [None if "op" not in x or "debt" not in x else div(x["op"] * 0.75, x["equity"] + x["debt"]) for x in ys]
    value, before = worth(ys), growth(ys[-3:-1], "rev") if len(ys) > 2 else None    # 직전 회계연도의 성장률
    return {
        "buffett": [("보수적으로 계산한 가치보다 싼가", yes(value, lambda v: v > cap)),
                    ("ROE 15% 넘는가", yes(roe[-1] if roe else None, lambda v: v > .15)),
                    ("ROE 15%를 다섯 번 중 네 번 이상 지켰나", yes(roe if len(roe) > 1 else None, lambda v: sum(x >= .15 for x in v) >= .8 * len(v))),
                    ("부채가 자본의 절반보다 적은가", yes(debt, lambda v: v < .5)),
                    ("영업이익률 15% 넘는가", yes(div(y.get("op"), y.get("rev")), lambda v: v > .15)),
                    ("유동비율 1.5 넘는가", yes(current, lambda v: v > 1.5))],
        "lynch": [("이익 성장에 비해 싼가 (PEG 1 미만)", False if y["net"] <= 0 or (earn is not None and earn <= 0) else yes(peg, lambda v: v < 1)),
                  ("이익이 연 10% 넘게 느는가", yes(earn, lambda v: v > .10)),
                  ("이익이 계속 늘었나", up),
                  ("부채가 자본의 35%보다 적은가", yes(debt, lambda v: v < .35)),
                  ("주식 수를 늘리지 않았나", yes(rates(ys, "shares", "shares") and ys[0]["shares"], lambda v: len(ys) > 1 and y["shares"] <= v * 1.01))],
        "graham": [("그레이엄 숫자보다 싼가", False if y["net"] <= 0 or y["equity"] <= 0 else cap < (22.5 * y["net"] * y["equity"]) ** .5),
                   ("그보다 3분의 1 이상 싼가", False if y["net"] <= 0 or y["equity"] <= 0 else cap < .67 * (22.5 * y["net"] * y["equity"]) ** .5),
                   ("장부 가치의 1.5배 아래인가", yes(pbr, lambda v: v < 1.5)),
                   ("모든 기간 흑자인가", all(x > 0 for x in nets) if len(nets) > 1 else None),
                   ("이익이 처음보다 3분의 1 이상 늘었나", nets[-1] > nets[0] * 4 / 3 if len(nets) > 1 and nets[0] > 0 else None),
                   ("유동비율 2 이상인가", yes(current, lambda v: v >= 2)),
                   ("부채가 자본의 절반보다 적은가", yes(debt, lambda v: v < .5))],
        "munger": [("시가총액 대비 잉여현금이 4% 이상인가", yes(y.get("fcf"), lambda v: v / cap >= .04)),
                   ("투하자본이익률 15% 넘는가", yes(roic[-1], lambda v: v > .15)),
                   ("모든 기간 15%를 넘었나", all(x > .15 for x in roic) if len(roic) > 1 and None not in roic else None),
                   ("매출총이익률 40% 넘는가", yes(gm[-1] if gm else None, lambda v: v > .4)),
                   ("매출총이익률이 줄지 않았나", gm[-1] >= gm[-2] - .01 if len(gm) > 1 else None),
                   ("번 돈의 80% 이상이 현금인가", yes(div(y.get("fcf"), y["net"]), lambda v: v > .8)),
                   ("유동비율 1.5 넘는가", yes(current, lambda v: v > 1.5))],
        "wood": [("매출이 20% 넘게 느는가", yes(sales, lambda v: v > .20)),
                 ("매출 성장이 빨라지는가", None if sales is None or before is None else sales > before),
                 ("매출총이익률 40% 넘는가", yes(gm[-1] if gm else None, lambda v: v > .4)),
                 ("매출총이익률이 좋아지는가", gm[-1] > gm[-2] if len(gm) > 1 else None),
                 ("매출의 5% 이상을 연구에 쓰는가", yes(div(y.get("rnd"), y.get("rev")), lambda v: v >= .05))]}


def vote(rules):
    """기준의 3분의 2 이상을 채우고 첫 기준도 맞으면 매수, 3분의 1 이하면 경계. 자료가 절반도 없으면 기권."""
    seen = [ok for _, ok in rules if ok is not None]
    if len(seen) * 2 < len(rules) or rules[0][1] is None:
        return None
    part = sum(seen) / len(seen)
    return 1 if part >= 2 / 3 and rules[0][1] else -1 if part <= 1 / 3 else 0


def judge(f, date, price):
    ys = known(f, date) if f else []
    if not ys or not ys[-1].get("shares"):
        return None
    if price * ys[-1]["shares"] < 0.05 * ys[-1]["equity"]:     # 주식 수 단위가 다른 회사 (버크셔 B주)
        return None
    rules = panel(ys, price)
    votes = {w: vote(r) for w, r in rules.items()}
    cast = [v for v in votes.values() if v is not None]
    if len(cast) < 3:
        return None
    seen = [ok for r in rules.values() for _, ok in r if ok is not None]
    return {"votes": votes, "score": round(sum(cast) / len(cast), 2), "fit": round(float(sum(seen) / len(seen)), 3), "end": ys[-1]["end"],
            "why": {w: [f"{'O' if ok else 'X'} {n}" for n, ok in r if ok is not None] for w, r in rules.items()}}


# ---------- 가상 계좌 ----------
def new():
    return {"v": 2, "start": START, "since": None, "cash": {m: START / 2 for m in BENCH}, "positions": [], "orders": [], "trades": [],
            "equity": [], "bench": {}, "month": {}, "last": {}, "review": {}, "log": []}


def value(acc, cfg, mkt=None):
    """지금 전부 팔면 손에 남는 돈."""
    return sum(v for m, v in acc["cash"].items() if mkt in (None, m)) + sum(
        p["qty"] * Costs(cfg, p["mkt"]).net(p["last"]) * p["fx"] for p in acc["positions"] if mkt in (None, p["mkt"]))


def close(acc, k, p, price, date, why):
    got = p["qty"] * k.net(price) * p["fx"]
    acc["cash"][p["mkt"]] += got
    acc["positions"].remove(p)
    pnl = p["back"] + got - p["cost"]
    acc["trades"].append({"sym": p["sym"], "mkt": p["mkt"], "in": p["date"], "out": date, "pnl": round(pnl),
                          "pct": round(pnl / p["cost"] * 100, 2), "why": why})
    acc["log"].append({"t": date, "sym": p["sym"], "mkt": p["mkt"], "act": "매도", "price": price, "why": why})


def trade_day(acc, cfg, mkt, date, data, fx, calm, live=True):
    k = Costs(cfg, mkt)
    for p in [x for x in acc["positions"] if x["mkt"] == mkt]:
        b = data.get(p["sym"])
        i = b.pos.get(date) if b else None
        if i is None:
            continue
        row, p["fx"] = b.df.iloc[i], fx
        split = float(row.get("Stock Splits", 0) or 0)
        if live and split > 0:      # 과거 시험의 시세에는 분할이 이미 반영돼 있음
            p["qty"] *= split
            p["stop"] /= split
            p["entry"] /= split
        got = p["qty"] * float(row.get("Dividends", 0) or 0) * fx * (1 - k.div_tax)
        p["back"] += got
        acc["cash"][mkt] += got
        p["last"] = b.c[i]
        out = next((o for o in acc["orders"] if o["sym"] == p["sym"] and o["act"] == "매도"), None)
        if out:
            close(acc, k, p, b.o[i], date, out["why"])
            acc["orders"].remove(out)
        elif b.l[i] <= p["stop"]:
            close(acc, k, p, min(b.o[i], p["stop"]), date, "비용까지 넣은 손실이 20%에 닿음")
    if calm:
        slot = value(acc, cfg, mkt) / SLOTS
        for o in [x for x in acc["orders"] if x["mkt"] == mkt and x["act"] == "매수"]:
            b = data.get(o["sym"])
            i = b.pos.get(date) if b else None
            held = [p for p in acc["positions"] if p["mkt"] == mkt]
            if i is None:
                continue
            acc["orders"].remove(o)
            money = min(slot, acc["cash"][mkt])
            if len(held) >= SLOTS or any(p["sym"] == o["sym"] for p in held) or money < 1000:
                continue
            entry = b.o[i] * (1 + k.slip)
            acc["cash"][mkt] -= money
            acc["positions"].append({"sym": o["sym"], "mkt": mkt, "date": date, "entry": entry, "qty": money / k.paid(entry) / fx,
                                     "cost": money, "back": 0.0, "last": b.c[i], "fx": fx,
                                     "stop": k.price_for(k.paid(entry) * (1 - MAX_LOSS)), "why": o["why"]})
            acc["log"].append({"t": date, "sym": o["sym"], "mkt": mkt, "act": "매수", "price": b.o[i], "why": o["why"]})


def explain(j):
    groups = {s: [WHO[w] for w, v in j["votes"].items() if v == s] for s in SAY}
    return ", ".join(f"{SAY[s]} {'·'.join(g)}" for s, g in groups.items() if g)


def review(acc, mkt, date, data, pool, books):
    """매달 첫 거래일 종가 뒤의 투표. 자료를 절반도 못 받았으면 다음 거래일에 다시."""
    rows = {}
    for s in pool:
        b = data.get(s)
        i = b.pos.get(date) if b else None
        j = judge(books.get(s), date, b.c[i]) if i is not None else None
        if j and not any(d > j["end"] and not 0.67 < x < 1.5 for d, x in zip(b.idx[:i + 1], b.df["Stock Splits"][:i + 1]) if x):
            rows[s] = j
    if len(rows) * 2 < len(pool):
        return False
    acc["month"][mkt], acc["review"][mkt] = date[:7], {"date": date, "rows": rows}
    acc["orders"] = [o for o in acc["orders"] if o["mkt"] != mkt]
    held = {p["sym"] for p in acc["positions"] if p["mkt"] == mkt}
    leave = {s for s in held if s in rows and rows[s]["score"] <= -AGREE}
    acc["orders"] += [{"sym": s, "mkt": mkt, "act": "매도", "why": "위원회 의견이 경계로 바뀜: " + explain(rows[s])} for s in leave]
    best = sorted((s for s in rows if rows[s]["score"] >= AGREE and s not in held), key=lambda s: (-rows[s]["score"], -rows[s]["fit"], s))
    acc["orders"] += [{"sym": s, "mkt": mkt, "act": "매수", "why": explain(rows[s])} for s in best[:SLOTS - len(held - leave)]]
    return True


def step(path, cfg, data, fx, pool, last, load, get=fetch):
    """봇이 처리한 날까지 따라갑니다. 끝까지 성공했을 때만 bot.py가 결과를 파일에 씁니다."""
    acc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else new()
    if acc.get("v") != 2:  # 국내 주식에 환율이 섞였던 기록은 버리고 새로 시작
        acc = new()
    if any(last[m] > acc["last"].get(m, "") for m in ("US",)):
        data = {**load(), **data}
    todo = []
    for m, sym in BENCH.items():
        days = [d for d in data[sym].idx if d <= last[m]] if sym in data else []
        after = acc["last"].get(m)
        todo += [(d, m) for d in (days[-1:] if after is None else [d for d in days if d > after])]
    for d, m in sorted(todo):
        process(acc, cfg, m, d, data, pool[m], fx(d) if m == "US" else 1.0, get)
    return acc


def process(acc, cfg, mkt, date, data, pool, fx, get=fetch, live=True):
    if date <= acc["last"].get(mkt, ""):
        return
    trade_day(acc, cfg, mkt, date, data, fx, crash.scale(data, mkt, date) == 1, live)
    if acc["month"].get(mkt) != date[:7]:
        every = list(dict.fromkeys([*pool, *(p["sym"] for p in acc["positions"] if p["mkt"] == mkt)]))
        books = {}
        with ThreadPoolExecutor(4) as ex:
            for part in (every[:4], every[4:]):         # 앞의 4개를 다 못 받으면 나머지는 시도하지 않음
                books.update(zip(part, ex.map(lambda s: get(s, mkt), part)))
                if not any(books.values()):
                    break
        review(acc, mkt, date, data, every, books)
    b = data.get(BENCH[mkt])
    i = b.pos.get(date) if b else None
    if i is not None:
        h = acc["bench"].setdefault(mkt, {"qty": START / 2 / b.c[i] / fx, "now": 0})
        row = b.df.iloc[i]
        h["qty"] *= ((live and float(row.get("Stock Splits", 0) or 0)) or 1) * (1 + float(row.get("Dividends", 0) or 0) * (1 - Costs(cfg, mkt).div_tax) / b.c[i])
        h["now"] = h["qty"] * b.c[i] * fx
    acc["since"], acc["last"][mkt] = acc["since"] or date, date
    point = [date, round(value(acc, cfg)), round(sum(acc["bench"].get(m, {"now": START / 2})["now"] for m in BENCH))]
    if acc["equity"] and acc["equity"][-1][0] >= date:
        acc["equity"][-1][1:] = point[1:]
    else:
        acc["equity"].append(point)


def drop(start, values):
    peak, worst = start, 0.0
    for v in values:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    return round(worst * 100, 2)


def view(acc, names, cfg):
    e, pct = acc["equity"], lambda v: round((v / acc["start"] - 1) * 100, 2)
    now, bench = e[-1][1:] if e else (acc["start"],) * 2
    name = lambda s: names.get(s, s)
    table = [{"sym": s, "mkt": m, "name": name(s), "score": j["score"], "votes": [SAY[j["votes"][w]] for w in WHO],
              "why": {WHO[w]: r for w, r in j["why"].items()}, "end": j["end"]}
             for m, r in acc["review"].items() for s, j in sorted(r["rows"].items(), key=lambda x: (-x[1]["score"], -x[1]["fit"]))]
    rows = []
    for p in acc["positions"]:
        gain = p["qty"] * Costs(cfg, p["mkt"]).net(p["last"]) * p["fx"] + p["back"] - p["cost"]
        rows.append({"name": name(p["sym"]), "mkt": p["mkt"], "date": p["date"], "entry": p["entry"], "last": p["last"], "stop": p["stop"],
                     "pnl": round(gain), "pct": round(gain / p["cost"] * 100, 2), "why": p["why"]})
    return {"start": acc["start"], "stock": round(sum(p["qty"] * p["last"] * p["fx"] for p in acc["positions"])), "since": acc["since"], "days": len(e), "now": now, "ret": pct(now), "bench_ret": pct(bench),
            "mdd": drop(acc["start"], [x[1] for x in e]), "who": list(WHO.values()), "table": table,
            "reviewed": {m: r["date"] for m, r in acc["review"].items()}, "rows": sorted(rows, key=lambda r: -r["pnl"]),
            "orders": [{**o, "name": name(o["sym"])} for o in acc["orders"]], "trades": len(acc["trades"]),
            "equity": [x[:2] for x in e], "bench": [[x[0], x[2]] for x in e],
            "log": [{**x, "name": name(x["sym"])} for x in reversed(acc["log"][-60:])]}


def markdown(v):
    md = ["### 월가 5인 위원회 (가상, 네 방식과 별도)", ""]
    if not v["since"]:
        return md + ["- 다음 거래일부터 시작합니다"]
    md += [f"**{v['now']:,}원** ({v['ret']:+.2f}%) · 지수 ETF였다면 {v['bench_ret']:+.2f}% · 최대 하락 {v['mdd']:.2f}%", ""]
    md += [f"- 보유 {r['name']}: {r['pct']:+.2f}%, {r['pnl']:+,}원" for r in v["rows"]]
    md += [f"- 다음 거래일 {o['act']} 예정 {o['name']}: {o['why']}" for o in v["orders"]]
    return md + ["", "다섯 사람의 실제 의견이 아니라, 그들이 쓰던 기준을 재무제표 숫자로 옮긴 투표입니다."]
