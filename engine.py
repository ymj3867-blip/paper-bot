"""가상 계좌: 체결, 손절, 절반 매도, 비용, 기록을 담당합니다. 실제 주문 기능은 없습니다."""
from datetime import timedelta
import pandas as pd
import bear
import crash
from strategies import (Bars, hoffman_setup, jeafx_zone, jeafx_intraday, trendline_broken, rsi_note, won)

# 매수 규칙은 같게 두고 매도만 바꿔서 비교합니다.
# 손익비는 모두 세금·수수료·미끄러짐을 뗀 뒤 손에 남는 돈으로 계산합니다.
# trail : 호프먼 원래 매도 (목표 3배, 50/80/90% 도달마다 그만큼 수익 보호)
# target: JeaFX 원래 매도 (직전 고점까지 전량 보유)
# half  : 내 매도 규칙 (2배에서 절반, 나머지는 본전 손절 + 추세선 이탈)
BOOKS = {
    "hoffman": {"name": "호프먼 원래 방식", "strategy": "hoffman", "exit": "trail"},
    "jeafx": {"name": "JeaFX 원래 방식", "strategy": "jeafx", "exit": "target"},
    "hoffman_my": {"name": "호프먼 + 내 매도", "strategy": "hoffman", "exit": "half"},
    "jeafx_my": {"name": "JeaFX + 내 매도", "strategy": "jeafx", "exit": "half"},
}
MARKET = {"KR": "069500", "US": "VOO"}


def new_book(cfg):
    a = cfg["계좌"]
    return {"cash": {"KR": a["국내_원"], "US": a["미국_추세매매_원"], "CORE": a["미국_장기보유_원"]},
            "positions": [], "pendings": [], "trades": [], "equity": [], "feed": []}


def setup_for(strategy, b, i):
    if strategy == "jeafx":
        return jeafx_zone(b, i)
    return hoffman_setup(b, i)


class Costs:
    def __init__(self, cfg, mkt):
        c = cfg["비용"]
        kr = mkt == "KR"
        self.buy_fee = c["국내_수수료"] if kr else c["미국_수수료"]
        self.sell_fee = (c["국내_수수료"] + c["국내_매도세"]) if kr else c["미국_수수료"]
        self.slip = c["미끄러짐"]
        self.div_tax = c["국내_배당세"] if kr else c["미국_배당세"]

    def paid(self, entry):
        """한 주를 살 때 실제로 나가는 돈."""
        return entry * (1 + self.buy_fee)

    def net(self, price):
        """이 가격에 팔면 손에 들어오는 돈."""
        return price * (1 - self.slip) * (1 - self.sell_fee)

    def price_for(self, money):
        """손에 이만큼 들어오려면 필요한 가격."""
        return money / ((1 - self.slip) * (1 - self.sell_fee))

    def share(self, entry, stop):
        """손절될 때 잃는 돈 중에서 세금·수수료·체결 오차가 차지하는 비중."""
        return 1 - (entry / (1 + self.slip) - stop) / (self.paid(entry) - self.net(stop))

    def reward(self, entry, stop, times):
        """손절 때 잃는 돈(비용 포함)의 몇 배를 비용을 떼고 벌 수 있는 가격."""
        return self.price_for(self.paid(entry) + times * (self.paid(entry) - self.net(stop)))


def note(book, p, date, act, price, why, pct=None):
    """언제, 얼마에, 왜 사고팔았는지 기록."""
    p["log"].append({"t": date, "act": act, "price": price, "why": why})
    book["feed"].append({"t": date, "sym": p["sym"], "mkt": p["mkt"], "act": act, "price": price,
                         "why": why, "pct": pct})


def open_position(book, cfg, mkt, sym, price, stop, date, fx, equity, max_pos, exit_mode, kind="swing",
                  goal=None, why="", market_up=None, extra=None, room=float("inf"), size=1.0, low=None):
    """잃을 금액(1%)에서 거꾸로 수량을 계산합니다. 못 사면 None."""
    k, risk = Costs(cfg, mkt), cfg["위험관리"]
    price *= 1 + k.slip
    dist = price - stop
    if dist <= 0 or not risk["손절폭_최소"] <= dist / price <= risk["손절폭_최대"]:
        return None
    if goal and goal < k.reward(price, stop, 3):  # 직전 고점까지 가도 비용을 떼면 1:3이 안 되는 자리
        return None
    lose = k.paid(price) - k.net(stop)  # 손절되면 한 주에 실제로 잃는 돈
    bucket = book["cash"][mkt] + sum(p["qty"] * p["last"] * p["fx"] for p in book["positions"]
                                     if p["mkt"] == mkt and p["kind"] != "core")
    amount = min(equity * risk["한번에_잃을_최대_비율"] / lose * price, bucket / max_pos,
                 book["cash"][mkt] / (1 + k.buy_fee)) * size
    if low:  # 하락장: 주식 비중이 한도를 넘지 않는 만큼만
        amount = min(amount, bucket * low["주식_한도"] - (bucket - book["cash"][mkt]))
        why += " · 하락장이라 작게 매수"
    elif size < 1:
        why += " · 폭락 경보 중이라 평소의 절반만 매수"
    if amount < 1000:
        return None
    qty = amount / (price * fx)
    if qty * lose * fx > room:  # 바로 손절되면 하루 손실 한도를 넘을 수 있음
        book.setdefault("blocked", []).append([date[:10], sym])
        return None
    cost = amount * (1 + k.buy_fee)
    book["cash"][mkt] -= cost
    target = k.reward(price, stop, 2 if exit_mode == "half" else 3)
    if exit_mode == "target" and goal:
        target = max(target, goal)
    p = {"sym": sym, "mkt": mkt, "kind": kind, "qty": qty, "qty0": qty, "entry": price, "stop": stop, "stop0": stop,
         "r": dist, "target": target, "exit": exit_mode,
         "half": False, "peak": price, "low": price, "date": date, "bars": 0, "cost": cost, "back": 0.0,
         "why": why, "log": [], "market_up": market_up, "risk": qty * lose * fx, "last": price, "fx": fx, "exit_next": None, **(extra or {})}
    book["positions"].append(p)
    note(book, p, date, "매수", price, why)
    return p


def skip(cfg, meta, k, sym, price, stop, market_up=None):
    """호프먼 매수에서 거를 자리. JeaFX는 과거 거래가 너무 적어 판단을 미루고 원래 규칙대로 둡니다."""
    if meta["strategy"] != "hoffman":
        return False
    r = cfg["위험관리"]
    return (sym in r.get("호프먼_제외_종목", [])                                      # 움직임이 작아 비용을 못 이김
            or (market_up is False and r.get("호프먼_약한_시장에서_쉬기", False))     # 지수가 전날 20일선 아래
            or k.share(price * (1 + k.slip), stop) > r.get("호프먼_비용_최대_비중", 1))  # 손절폭이 좁아 비용 부담이 큼


def sure(cfg, k, price, stop, market_up, size):
    """단타를 해도 되는 드문 자리: 지수가 20일선 위, 폭락 경보 없음, 비용이 손실의 15% 이하. 이겨야만 하는 자리라는 뜻은 아닙니다."""
    d = cfg["단타"]
    return not d.get("확실한_자리만") or (market_up is True and size == 1 and k.share(price * (1 + k.slip), stop) <= d["비용_최대_비중"])


def loss_type(p, pnl, reason):
    """손실 거래를 나중에 분석할 수 있게 사실 기준으로 분류."""
    if pnl > 0:
        return None
    best = (p["peak"] - p["entry"]) / p["r"]
    tags = []
    if pnl < -1.3 * p["risk"]:
        tags.append("손절가보다 더 밀려 체결(갭 하락·비용)")
    if best < 0.3:
        tags.append("사자마자 밀림(자리 자체가 실패)")
    elif best >= 1:
        tags.append(f"한때 손절폭의 {best:.1f}배까지 벌었다가 되돌림(수익 보호 부족)")
    else:
        tags.append("힘이 약해 목표까지 못 감")
    if reason in ("보유 기간 끝", "장 마감 청산"):
        tags.append("시간 안에 방향이 안 나옴")
    if p["market_up"] is False:
        tags.append("시장 전체가 20일선 아래일 때 매수")
    return " / ".join(tags)


def sell(book, cfg, p, qty, price, date, fx, reason):
    k = Costs(cfg, p["mkt"])
    price *= 1 - k.slip
    got = qty * price * fx * (1 - k.sell_fee)
    book["cash"]["CORE" if p["kind"] == "core" else p["mkt"]] += got
    p["back"] += got
    p["qty"] -= qty
    done = p["qty"] <= p["qty0"] * 1e-9
    note(book, p, date, "매도" if done else "절반 매도", price, reason,
         round((p["back"] / p["cost"] - 1) * 100, 2) if done else round((price / p["entry"] - 1) * 100, 2))
    if p["qty"] <= p["qty0"] * 1e-9:
        book["positions"].remove(p)
        pnl = p["back"] - p["cost"]
        book["trades"].append({
            "sym": p["sym"], "mkt": p["mkt"], "kind": p["kind"], "in": p["date"], "out": date,
            "entry": round(p["entry"], 4), "exit": round(price, 4), "pnl": round(pnl),
            "pct": round(pnl / p["cost"] * 100, 2), "R": round(pnl / p["risk"], 2),
            "half": p["half"], "reason": reason, "why": p["why"], "log": p["log"],
            "stop0": p["stop0"], "target": p["target"], "market_up": p["market_up"],
            "rsi": p.get("rsi"), "rsi_tops": p.get("rsi_tops"),
            "best": round((p["peak"] - p["entry"]) / p["r"], 2) if p["r"] else None,
            "worst": round((p["low"] - p["entry"]) / p["r"], 2) if p["r"] else None,
            "loss": loss_type(p, pnl, reason)})


def manage_bar(book, cfg, p, o, h, l, date, fx):
    """봉 하나 안에서 손절/절반 매도. 둘 다 닿았으면 손절이 먼저였다고 봅니다(불리하게)."""
    p["low"] = min(p["low"], max(l, min(o, p["stop"])))
    if o <= p["stop"] or l <= p["stop"]:
        why = "본전 손절" if p["half"] else ("수익 보호" if p["stop"] > p["entry"] else "손절")
        sell(book, cfg, p, p["qty"], min(o, p["stop"]), date, fx, why)
        return
    if h >= p["target"] and not p["half"]:
        price = max(o, p["target"])
        if p["exit"] == "half":
            sell(book, cfg, p, p["qty"] / 2, price, date, fx, "비용을 떼고 손익비 2배, 손절선을 본전으로 올림")
            k = Costs(cfg, p["mkt"])
            p["half"], p["stop"] = True, k.price_for(k.paid(p["entry"]))
        else:
            p["peak"] = max(p["peak"], price)
            sell(book, cfg, p, p["qty"], price, date, fx, "목표 도달")
            return
    p["peak"] = max(p["peak"], h)
    if p["exit"] == "trail":
        gain, goal = p["peak"] - p["entry"], p["target"] - p["entry"]
        lock = next((x for x in (0.9, 0.8, 0.5) if gain >= x * goal), None)
        if lock:
            p["stop"] = max(p["stop"], p["entry"] + gain * lock)


def try_fill(order, o, h, l, prev_close, gap):
    """대기 주문이 이 봉에서 체결됐는지. 체결가 또는 None."""
    if prev_close and o > prev_close * (1 + gap):
        return None
    if order["type"] == "stop":
        return max(o, order["entry"]) if h > order["entry"] else None
    if l > order["entry"] or o <= order["stop"]:
        return None
    return min(o, order["entry"])


def close_fill(q, h, l, c, chase):
    """종가 매수: 장중에 자리에 닿았고 종가도 조건을 지켰으면 종가에 삽니다. 매수 가격보다 너무 오른 채 끝나면 사지 않습니다."""
    ok = h >= q["entry"] and c >= q["entry"] if q["type"] == "stop" else l <= q["entry"] and c > q["stop"]
    return c if ok and c <= q["entry"] * (1 + chase) else None


def stopped_same_bar(order_type, p, o, l, c):
    """산 봉 안에서 손절까지 갔는지. 되돌림 매수는 산 뒤에 저가가 나오므로 확실하고,
    돌파 매수는 순서를 알 수 없어서 양봉이면 저가가 먼저, 음봉이면 고가가 먼저였다고 봅니다."""
    if l > p["stop"]:
        return False
    return order_type == "limit" or c < o or c <= p["stop"]


def total_equity(book):
    return sum(book["cash"].values()) + sum(p["qty"] * p["last"] * p["fx"] for p in book["positions"])


def stop_risk(p, k):
    """지금 가격에서 손절선까지 밀리면 줄어드는 돈(파는 비용 포함)."""
    return max(p["last"] - k.net(p["stop"]), 0) * p["qty"] * p["fx"] if p["kind"] != "core" else 0.0


def loss_room(book, cfg, mkt, date):
    """오늘 더 잃어도 되는 돈. 하루 한도(전날 계좌 잔액의 몇 %)에서 오늘 이미 잃은 돈과,
    들고 있는 종목이 전부 손절될 때 잃을 돈을 미리 뺍니다. 장 시작 전에 아는 값만 씁니다."""
    now = total_equity(book)
    base = next((v for d, v in reversed(book["equity"]) if d < date), now)
    return (base * cfg["위험관리"].get("하루_최대_손실_비율", 0.03) - max(base - now, 0)
            - sum(stop_risk(p, Costs(cfg, mkt)) for p in book["positions"] if p["mkt"] == mkt))


def event_soon(cfg, mkt, date):
    d = pd.Timestamp(date)
    nxt = d + timedelta(days=1)
    while nxt.weekday() > 4 or str(nxt.date()) in cfg.get("휴장일", {}).get(mkt, []):
        nxt += timedelta(days=1)
    return next((e["이름"] for e in cfg["이벤트"]
                 if e["시장"] == mkt and d < pd.Timestamp(e["날짜"]) <= nxt), None)


def leaders(data, syms, date, top, days=20):
    """전날까지 20거래일의 거래대금·거래량 순위를 합쳐 상위 종목을 고릅니다."""
    rows = []
    for s in syms:
        b = data.get(s)
        i = b.pos.get(date) if b else None
        if i is None or i < days:
            continue
        v, c = b.v[i - days:i], b.c[i - days:i]
        rows.append((s, (v * c).mean(), v.mean()))
    if not rows:
        return []
    t = pd.DataFrame(rows, columns=["s", "val", "vol"]).set_index("s").rank(ascending=False)
    t["sum"] = t["val"] + t["vol"]
    return list(t.sort_values(["sum", "val"]).index[:top])


def process_day(book, meta, cfg, mkt, date, data, fx, kr_syms, m5=None, live=True):
    risk, hold = cfg["위험관리"], cfg["보유기간"]
    max_pos = risk["국내_최대_종목"] if mkt == "KR" else risk["미국_최대_종목"]
    k = Costs(cfg, mkt)
    room = loss_room(book, cfg, mkt, date)
    low = bear.rule(cfg, data, mkt, date)
    size = min(crash.scale(data, mkt, date), low["크기"] if low else 1.0)

    # 1) 보유 종목 관리
    for p in [x for x in book["positions"] if x["mkt"] == mkt]:
        b = data.get(p["sym"])
        i = b.pos.get(date) if b else None
        if i is None:
            continue
        row = b.df.iloc[i]
        split = float(row.get("Stock Splits", 0) or 0)
        if live and split > 0:
            p["qty"] *= split
            p["qty0"] *= split
            for f in ("entry", "stop", "stop0", "target", "r", "peak", "low", "last"):
                p[f] /= split
        p["fx"] = fx
        div = float(row.get("Dividends", 0) or 0)
        if div > 0:
            got = p["qty"] * div * fx * (1 - k.div_tax)
            book["cash"]["CORE" if p["kind"] == "core" else mkt] += got
            p["back"] += got
        if p["kind"] == "core":
            p["last"] = b.c[i]
            continue
        p["bars"] += 1
        if p["exit_next"]:
            sell(book, cfg, p, p["qty"], b.o[i], date, fx, p["exit_next"])
            continue
        manage_bar(book, cfg, p, b.o[i], b.h[i], b.l[i], date, fx)
        p["last"] = b.c[i]

    m = data.get(MARKET[mkt])
    mi = m.pos.get(date) if m else None
    market_up = bool(m.c[mi - 1] > m.ema20[mi - 1]) if mi else None

    # 2) 어제 걸어 둔 매수 대기 체결
    equity = total_equity(book)
    for q in [x for x in book["pendings"] if x["mkt"] == mkt]:
        b = data.get(q["sym"])
        i = b.pos.get(date) if b else None
        held = [p for p in book["positions"] if p["mkt"] == mkt and p["kind"] != "core"]
        if not i or len(held) >= max_pos or any(p["sym"] == q["sym"] for p in held):
            continue
        late, gap = risk.get("매수_시점") == "종가", risk["시가_급등시_매수취소"]
        if low and not bear.strong(b, date):
            continue  # 하락장에는 혼자 강한 종목만
        price = close_fill(q, b.h[i], b.l[i], b.c[i], gap) if late else try_fill(q, b.o[i], b.h[i], b.l[i], b.c[i - 1], gap)
        if price is None or skip(cfg, meta, k, q["sym"], price, q["stop"], market_up):
            continue
        p = open_position(book, cfg, mkt, q["sym"], price, q["stop"], date, fx, equity, max_pos, meta["exit"],
                          goal=q["goal"], why=q["why"], market_up=market_up, extra=rsi_note(b, i - 1), room=room, size=size, low=low)
        if p:
            room -= p["risk"]
            p["bars"], p["last"] = 1, b.c[i]
            if not late and stopped_same_bar(q["type"], p, b.o[i], b.l[i], b.c[i]):
                p["low"] = p["stop"]
                sell(book, cfg, p, p["qty"], p["stop"], date, fx, "산 날 바로 손절")
    book["pendings"] = [q for q in book["pendings"] if q["mkt"] != mkt]

    # 3) 미국 장기 보유분은 첫날 종가에 매수 (아직 상장 전이면 상장 후 매수)
    if mkt == "US":
        core = cfg["종목"]["미국_장기보유"]
        have = {p["sym"] for p in book["positions"] if p["kind"] == "core"}
        for s in core:
            if s in have or s not in data or date not in data[s].pos:
                continue
            each = cfg["계좌"]["미국_장기보유_원"] / len(core)
            price = data[s].c[data[s].pos[date]]
            qty = each / (1 + k.buy_fee) / (price * fx)
            book["positions"].append({"sym": s, "mkt": mkt, "kind": "core", "qty": qty, "qty0": qty,
                "entry": price, "stop": 0, "stop0": 0, "low": price, "why": "장기 보유", "log": [], "market_up": None,
                "target": 0, "r": 0, "exit": "hold", "half": False,
                "peak": price, "date": date, "bars": 0, "cost": each, "back": 0.0, "risk": 0,
                "last": price, "fx": fx, "exit_next": None})
            book["cash"]["CORE"] -= each

    # 4) 단타 재현 (국내, 5분봉)
    if mkt == "KR" and m5 and cfg["단타"]["사용"]:
        day_trades(book, meta, cfg, date, m5, max_pos, market_up, room, size)

    # 5) 종가 기준 정리
    ev = event_soon(cfg, mkt, date)
    for p in [x for x in book["positions"] if x["mkt"] == mkt and x["kind"] == "swing"]:
        b = data.get(p["sym"])
        i = b.pos.get(date) if b else None
        if i is None or p["exit_next"]:
            continue
        running = p["half"] or (p["exit"] != "half" and p["peak"] - p["entry"] >= (p["target"] - p["entry"]) / 2)
        limit = hold["스윙_절반매도_후_거래일"] if running else hold["스윙_절반매도_전_거래일"]
        if ev and not running:
            sell(book, cfg, p, p["qty"], b.c[i], date, fx, f"{ev} 전 정리")
        elif p["bars"] >= limit:
            sell(book, cfg, p, p["qty"], b.c[i], date, fx, "보유 기간 끝")
        elif p["half"] and trendline_broken(b, i):
            p["exit_next"] = "추세선 이탈"

    # 6) 내일 매수 대기 만들기
    after = str((pd.Timestamp(date) + timedelta(days=1)).date())  # 오늘 종가까지 보고 내일 기준을 정함
    if not ev:
        syms = (leaders(data, kr_syms, date, cfg["종목"]["국내_후보_수"]) if mkt == "KR"
                else cfg["종목"]["미국_추세매매"])
        for s in syms:
            b = data.get(s)
            i = b.pos.get(date) if b else None
            if i is None or any(p["sym"] == s and p["kind"] != "core" for p in book["positions"]):
                continue
            if bear.rule(cfg, data, mkt, after) and not bear.strong(b, after):
                continue
            q = setup_for(meta["strategy"], b, i)
            if q and skip(cfg, meta, k, s, q["entry"], q["stop"]):
                continue
            if q and q["goal"] and q["goal"] < k.reward(q["entry"] * (1 + k.slip), q["stop"], 3):
                continue  # 비용을 떼면 1:3이 안 되는 자리
            if q and risk["손절폭_최소"] <= 1 - q["stop"] / q["entry"] <= risk["손절폭_최대"]:
                book["pendings"].append({"sym": s, "mkt": mkt, "type": q["type"], "date": date,
                                         "entry": float(q["entry"]), "stop": float(q["stop"]),
                                         "goal": float(q["goal"]) if q["goal"] else None, "why": q["why"]})

    eq = round(total_equity(book))
    if book["equity"] and book["equity"][-1][0] >= date:  # 늦게 들어온 날은 최신 금액만 갱신
        book["equity"][-1][1] = eq
    else:
        book["equity"].append([date, eq])


def day_trades(book, meta, cfg, date, m5, max_pos, market_up=None, room=float("inf"), size=1.0):
    """장이 끝난 뒤 5분봉을 처음부터 다시 돌리며, 그 시각까지의 정보만으로 단타를 재현합니다."""
    d, gap = cfg["단타"], cfg["위험관리"]["시가_급등시_매수취소"]
    today = {}
    for s, (b5, b60) in m5.items():
        idx = [i for i, t in enumerate(b5.idx) if t.strftime("%Y-%m-%d") == date]
        if len(idx) > 20:
            today[s] = (b5, b60, idx[0], {b5.idx[i].strftime("%H:%M"): i for i in idx})
    if not today:
        return
    zones = {}
    if meta["strategy"] == "jeafx":
        for s, (_, b60, _, _) in today.items():
            past = [i for i, t in enumerate(b60.idx) if t.strftime("%Y-%m-%d") < date]
            if past:
                zones[s] = jeafx_zone(b60, past[-1])
    held_swing = {p["sym"] for p in book["positions"]}
    count, pos, value = 0, None, dict.fromkeys(today, 0.0)
    times = sorted(set().union(*(x[3] for x in today.values())))
    for t in times:
        if pos:
            b5, i = today[pos["sym"]][0], today[pos["sym"]][3].get(t)
            if i is not None:
                if t >= d["강제_청산"]:
                    sell(book, cfg, pos, pos["qty"], b5.o[i], f"{date} {t}", 1.0, "장 마감 청산")
                else:
                    manage_bar(book, cfg, pos, b5.o[i], b5.h[i], b5.l[i], f"{date} {t}", 1.0)
                    pos["last"] = b5.c[i]
                if pos not in book["positions"]:
                    pos = None
        elif d["진입_시작"] <= t <= d["진입_마감"] and count < d["하루_최대_횟수"]:
            busy = sum(p["mkt"] == "KR" for p in book["positions"])
            top = sorted(value, key=value.get, reverse=True)[:cfg["종목"]["국내_후보_수"]]
            for s in top if busy < max_pos else []:
                b5, _, start, at = today[s]
                i = at.get(t)
                if i is None or i <= start or s in held_swing:
                    continue
                if meta["strategy"] == "jeafx":
                    q = jeafx_intraday(b5, i - 1, start, zones[s]) if zones.get(s) else None
                else:
                    q = setup_for(meta["strategy"], b5, i - 1)
                    if q and q["made"] < start:
                        q = None
                price = try_fill(q, b5.o[i], b5.h[i], b5.l[i], b5.c[i - 1], gap) if q else None
                k = Costs(cfg, "KR")
                if price is None or skip(cfg, meta, k, s, price, q["stop"], market_up) or not sure(cfg, k, price, q["stop"], market_up, size):
                    continue
                pos = open_position(book, cfg, "KR", s, price, q["stop"], f"{date} {t}", 1.0,
                                    total_equity(book), max_pos, meta["exit"], "day",
                                    goal=q["goal"], why=q["why"], market_up=market_up,
                                    extra=rsi_note(b5, i - 1), room=room, size=size)
                if pos:
                    count += 1
                    room -= pos["risk"]
                    pos["last"] = b5.c[i]
                    if stopped_same_bar(q["type"], pos, b5.o[i], b5.l[i], b5.c[i]):
                        pos["low"] = pos["stop"]
                        sell(book, cfg, pos, pos["qty"], pos["stop"], f"{date} {t}", 1.0, "사자마자 손절")
                        pos = None
                    break
        for s, (b5, _, _, at) in today.items():
            if t in at:
                value[s] += b5.c[at[t]] * b5.v[at[t]]
    if pos:  # 마감 봉이 빠진 경우에도 하루를 넘기지 않음
        sell(book, cfg, pos, pos["qty"], pos["last"], date, 1.0, "장 마감 청산")


def stats(book, start):
    t = [x for x in book["trades"] if x["kind"] != "core"]
    wins = [x["pnl"] for x in t if x["pnl"] > 0]
    loss = [-x["pnl"] for x in t if x["pnl"] <= 0]
    peak, mdd = start, 0.0
    for _, v in book["equity"]:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    now = book["equity"][-1][1] if book["equity"] else start
    active = sum(x["pnl"] for x in t) + sum(p["back"] + p["qty"] * p["last"] * p["fx"] - p["cost"]
                                           for p in book["positions"] if p["kind"] != "core")
    return {"equity": now, "active": round(active), "ret": round((now / start - 1) * 100, 2), "mdd": round(mdd * 100, 2),
            "trades": len(t), "win": round(len(wins) / len(t) * 100, 1) if t else None,
            "avgR": round(sum(x["R"] for x in t) / len(t), 2) if t else None,
            "pf": round(sum(wins) / sum(loss), 2) if sum(loss) > 0 else None}
