"""영상 방법(9 EMA + VWAP) 가상 계좌 두 개. 실제 주문 기능은 없습니다.

원본: 인스타그램 @_austintrades 영상 그대로. 미국 SPY·QQQ·IWM 3분봉에서 9 EMA가 VWAP(OHLC 평균, 하루 단위)을
  위로 뚫고 봉도 그 위에서 끝나면 상승 쪽, 아래로 뚫으면 하락 쪽에 들어가고, 봉이 9 EMA를 반대로 넘어 끝나면 나옵니다. 당일 청산.
  영상은 옵션을 쓰지만 무료 옵션 시세가 없어 ETF 가격 변화로 계산합니다. 그래서 "-25~30% 손절"은 빠져 있습니다.
고친 방식: 같은 신호를 일봉 스윙으로. 9일 EMA가 20일 VWAP을 위로 뚫고 종가도 위면 다음 거래일 시가에 매수,
  9일 EMA가 20일 VWAP 아래로 내려가면 다음 거래일 시가에 매도. 비용까지 넣은 손실이 20%면 바로 매도. 하락 쪽은 하지 않습니다.
"""
import numpy as np
import pandas as pd
import crash
from engine import Costs
from wall import BENCH, START, close, drop, value

FAST, SLOW, SLOTS, MAX_LOSS = 9, 20, 5, 0.20
FAST_SYMS = ["SPY", "QQQ", "IWM"]


def lines(b):
    """(9일 EMA, 20일 VWAP). 한 번 계산하면 시세 객체에 저장."""
    if not hasattr(b, "vwap_lines"):
        c, v = pd.Series(np.asarray(b.c, float)), pd.Series(np.asarray(b.v, float))
        mid = pd.Series((np.asarray(b.o, float) + b.h + b.l + b.c) / 4)
        b.vwap_lines = c.ewm(span=FAST, adjust=False).mean().values, ((mid * v).rolling(SLOW).sum() / v.rolling(SLOW).sum()).values
    return b.vwap_lines


def crossed(b, i):
    e, w = lines(b)
    return i > SLOW + FAST and e[i - 1] <= w[i - 1] and e[i] > w[i] and b.c[i] > max(e[i], w[i])


def new():
    return {"v": 2, "start": START, "since": None, "cash": {m: START / 2 for m in BENCH}, "positions": [], "orders": [], "trades": [],
            "equity": [], "last": {}, "log": [], "bench": {}, "fast": {"cash": START, "since": None, "last": "", "equity": [], "trades": []}}


def process(acc, cfg, mkt, date, data, pool, fx, live=True, pick=crossed):
    k = Costs(cfg, mkt)
    if date <= acc["last"].get(mkt, ""):
        return
    for p in [x for x in acc["positions"] if x["mkt"] == mkt]:
        b = data.get(p["sym"])
        i = b.pos.get(date) if b else None
        if i is None:
            continue
        row, p["fx"] = b.df.iloc[i], fx
        split = float(row.get("Stock Splits", 0) or 0)
        if live and split > 0:
            p["qty"], p["stop"], p["entry"] = p["qty"] * split, p["stop"] / split, p["entry"] / split
        got = p["qty"] * float(row.get("Dividends", 0) or 0) * fx * (1 - k.div_tax)
        p["back"] += got
        acc["cash"][mkt] += got
        p["last"] = b.c[i]
        if p.get("out"):
            close(acc, k, p, b.o[i], date, "9일 EMA가 20일 VWAP 아래로 내려감")
        elif b.l[i] <= p["stop"]:
            close(acc, k, p, min(b.o[i], p["stop"]), date, "비용까지 넣은 손실이 20%에 닿음")
    for o in [x for x in acc["orders"] if x["mkt"] == mkt]:
        b, held = data.get(o["sym"]), [p for p in acc["positions"] if p["mkt"] == mkt]
        i = b.pos.get(date) if b else None
        money = min(value(acc, cfg, mkt) / SLOTS, acc["cash"][mkt]) * crash.scale(data, mkt, date)
        if i is None or len(held) >= SLOTS or money < 1000 or any(p["sym"] == o["sym"] for p in held):
            continue
        entry = b.o[i] * (1 + k.slip)
        acc["cash"][mkt] -= money
        acc["positions"].append({"sym": o["sym"], "mkt": mkt, "date": date, "entry": entry, "qty": money / k.paid(entry) / fx, "cost": money, "back": 0.0,
                                 "last": b.c[i], "fx": fx, "stop": k.price_for(k.paid(entry) * (1 - MAX_LOSS)), "why": "9일 EMA가 20일 VWAP을 위로 뚫음"})
        acc["log"].append({"t": date, "sym": o["sym"], "mkt": mkt, "act": "매수", "price": float(b.o[i]), "why": "9일 EMA가 20일 VWAP을 위로 뚫음"})
    ready = []
    for s in dict.fromkeys([*pool, *(p["sym"] for p in acc["positions"] if p["mkt"] == mkt)]):
        b = data.get(s)
        i = b.pos.get(date) if b else None
        if i is None:
            continue
        p = next((x for x in acc["positions"] if x["sym"] == s), None)
        if p:
            e, w = lines(b)
            p["out"] = bool(e[i] < w[i])
        elif s in pool and pick(b, i):
            ready.append((float(b.c[i] * b.v[i] / max(np.mean((b.c * b.v)[max(0, i - 20):i]), 1)), s))     # 평소보다 거래가 많이 몰린 순서
    acc["orders"] = [o for o in acc["orders"] if o["mkt"] != mkt] + [{"sym": s, "mkt": mkt} for _, s in sorted(ready, reverse=True)[:SLOTS]]
    b = data.get(BENCH[mkt])
    i = b.pos.get(date) if b else None
    if i is not None:
        h, row = acc["bench"].setdefault(mkt, {"qty": START / 2 / b.c[i] / fx, "now": 0}), b.df.iloc[i]
        h["qty"] *= ((live and float(row.get("Stock Splits", 0) or 0)) or 1) * (1 + float(row.get("Dividends", 0) or 0) * (1 - k.div_tax) / b.c[i])
        h["now"] = h["qty"] * b.c[i] * fx
    acc["since"], acc["last"][mkt] = acc["since"] or date, date
    point = [date, round(value(acc, cfg)), round(sum(acc["bench"].get(m, {"now": START / 2})["now"] for m in BENCH))]
    if acc["equity"] and acc["equity"][-1][0] >= date:
        acc["equity"][-1][1:] = point[1:]
    else:
        acc["equity"].append(point)


# ---------- 영상 원본 (3분봉) ----------
def fast_day(bars):
    """하루치 3분봉에서 [(방향, 들어간 가격, 나온 가격, 시각, 시각)]. bars에는 앞 날 봉도 있어야 EMA가 이어집니다."""
    day = bars.index.strftime("%Y-%m-%d")
    mid, ema = bars[["Open", "High", "Low", "Close"]].mean(axis=1), bars["Close"].ewm(span=FAST, adjust=False).mean()
    x = bars.assign(e=ema)[day == day[-1]]
    v = x["Volume"].cumsum().replace(0, np.nan)
    w, e, c = ((mid[x.index] * x["Volume"]).cumsum() / v).values, x["e"].values, x["Close"].values
    out, side, at = [], 0, 0
    for i in range(2, len(x)):
        if side and ((c[i] - e[i]) * side < 0 or i == len(x) - 1):
            out.append((side, float(c[at]), float(c[i]), str(x.index[at])[11:16], str(x.index[i])[11:16]))
            side = 0
        if not side and i < len(x) - 2:
            up = e[i - 1] <= w[i - 1] and e[i] > w[i] and c[i] > max(e[i], w[i])
            down = e[i - 1] >= w[i - 1] and e[i] < w[i] and c[i] < min(e[i], w[i])
            side, at = (1 if up else -1 if down else 0), i
    return out


def fast_process(acc, cfg, minute, last):
    """minute: {종목: 1분봉}. 아직 처리하지 않은 미국 거래일을 하루씩. 종목마다 계좌의 3분의 1."""
    f, k = acc["fast"], Costs(cfg, "US")
    three = {s: d.resample("3min", origin="start_day").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
             for s, d in minute.items() if d is not None and len(d)}
    if len(three) < len(FAST_SYMS):     # 하나라도 못 받으면 건너뛰고 다음 실행 때 다시
        return
    days = sorted({x for d in three.values() for x in d.index.strftime("%Y-%m-%d")})[1:]     # 첫날은 EMA 준비용
    for day in [x for x in days if (x > f["last"] if f["last"] else x == max([y for y in days if y <= last], default="")) and x <= last]:
        gain = 0.0
        for s, d in three.items():
            d = d[d.index.strftime("%Y-%m-%d") <= day]
            if not len(d) or d.index[-1].strftime("%Y-%m-%d") != day or (d.index.strftime("%Y-%m-%d") == day).sum() < 60:
                continue
            for side, a, z, t0, t1 in fast_day(d):
                r = side * (z / a - 1) - 2 * (k.slip + k.buy_fee)
                gain += f["cash"] / len(FAST_SYMS) * r
                f["trades"].append({"sym": s, "day": day, "side": side, "in": t0, "out": t1, "pct": round(r * 100, 3)})
        f["cash"] += gain
        f["since"], f["last"] = f["since"] or day, day
        f["equity"].append([day, round(f["cash"])])


def step(acc, cfg, data, pool, fx, last, load, minute):
    if acc.get("v") != 2:  # 국내 주식에 환율이 섞였던 기록은 버리고 새로 시작
        acc = {**new(), "fast": acc["fast"]}
    if last["US"] > acc["last"].get("US", ""):
        data = {**load(), **data}
        fast_process(acc, cfg, minute(), last["US"])
    todo = []
    for m, sym in BENCH.items():
        days = [d for d in data[sym].idx if d <= last[m]] if sym in data else []
        after = acc["last"].get(m)
        todo += [(d, m) for d in (days[-1:] if after is None else [d for d in days if d > after])]
    for d, m in sorted(todo):
        process(acc, cfg, m, d, data, pool[m], fx(d) if m == "US" else 1.0)
    return acc


def view(acc, names, cfg):
    e, f, pct = acc["equity"], acc["fast"], lambda v: round((v / acc["start"] - 1) * 100, 2)
    now, bench = e[-1][1:] if e else (acc["start"],) * 2
    name, rows = lambda s: names.get(s, s), []
    for p in acc["positions"]:
        gain = p["qty"] * Costs(cfg, p["mkt"]).net(p["last"]) * p["fx"] + p["back"] - p["cost"]
        rows.append({"name": name(p["sym"]), "mkt": p["mkt"], "date": p["date"], "entry": p["entry"], "stop": p["stop"], "out": bool(p.get("out")),
                     "pnl": round(gain), "pct": round(gain / p["cost"] * 100, 2)})
    win = lambda t: round(sum(x["pct"] > 0 for x in t) / len(t) * 100) if t else None
    return {"start": acc["start"], "since": acc["since"], "days": len(e), "now": now, "ret": pct(now), "bench_ret": pct(bench),
            "stock": round(sum(p["qty"] * p["last"] * p["fx"] for p in acc["positions"])), "mdd": drop(acc["start"], [x[1] for x in e]),
            "trades": len(acc["trades"]), "win": win(acc["trades"]), "rows": sorted(rows, key=lambda r: -r["pnl"]),
            "orders": [{"name": name(o["sym"]), "mkt": o["mkt"]} for o in acc["orders"]], "log": [{**x, "name": name(x["sym"])} for x in acc["log"][-60:][::-1]],
            "equity": [x[:2] for x in e], "bench": [[x[0], x[2]] for x in e],
            "fast": {"since": f["since"], "now": round(f["cash"]), "ret": pct(f["cash"]), "trades": len(f["trades"]), "win": win(f["trades"]),
                     "equity": f["equity"], "last": f["trades"][-10:][::-1]}}


def markdown(v):
    md = ["### 영상 방법 (9 EMA + VWAP, 가상)", ""]
    if not v["since"]:
        return md + ["- 다음 거래일부터 시작합니다"]
    f = v["fast"]
    md += [f"- 고친 방식(일봉 스윙): **{v['now']:,}원** ({v['ret']:+.2f}%) · 지수 ETF였다면 {v['bench_ret']:+.2f}% · 끝난 거래 {v['trades']}번",
           f"- 영상 원본(3분봉): {f['now']:,}원 ({f['ret']:+.2f}%) · 거래 {f['trades']}번"]
    md += [f"- 보유 {r['name']}: {r['pct']:+.2f}%{' · 다음 거래일 매도' if r['out'] else ''}" for r in v["rows"]]
    return md + [f"- 다음 거래일 매수 후보 {o['name']}" for o in v["orders"]]
