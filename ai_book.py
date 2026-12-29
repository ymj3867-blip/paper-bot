"""다섯 번째 가상 계좌: 종목 고르는 AI. 실제 주문 기능은 없습니다.

1) 자료 모으기   학습 자료가 정해 둔 날수만큼 쌓일 때까지 기다림
2) 정식 심사     미리 정한 날에만, 최대 4번. 통과하면 다음 거래일부터 가상 계좌가 저절로 열림
3) 가상 매매     매일 종가 뒤 고르고 다음 거래일 시가에 사서 5거래일째 종가에 팖 (심사한 방법 그대로)
   폭락 경보 중에는 평소의 절반만 삼
   하루 손실이 3%에 닿으면 다음 거래일은 새로 사지 않음 (손절선이 없어 미리 막지는 못함)
4) 최종 심사     가상 계좌 100거래일부터 50일마다. 통과해도 실제 매매로 이어지지 않고 사람이 결정

국내와 미국은 따로 심사하고 따로 엽니다. 네 방식의 계좌와 매매에는 영향을 주지 않습니다.
"""
import json
import crash
from learn import AI, FEATURES, dataset, digest, fit, journal, load, choose, proof, walk_forward

MARKETS, BENCH = {"KR": "국내", "US": "미국"}, {"KR": "069500", "US": "VOO"}
START = 10_000_000                              # 시장마다. 환율 변동은 빼고 종목 수익률만 반영
LOOKS = [105, 145, 185, 225]                    # 학습 자료가 이만큼 쌓인 날에만 심사
DAY_LOSS = -3.0                                 # 하루에 이만큼 줄면 다음 거래일 새 매수를 쉼
MAX_DROP, LIVE_DAYS, LIVE_STEP, LIVE_TRADES, LIVE_SURE = -10.0, 100, 50, 100, 99.0
RULES = {"ai": AI, "features": FEATURES, "looks": LOOKS, "drop": MAX_DROP, "day_loss": DAY_LOSS,
         "crash": [crash.ONE_DAY, crash.FIVE_DAYS, crash.LINE, crash.SIZE],
         "live": [LIVE_DAYS, LIVE_STEP, LIVE_TRADES, LIVE_SURE]}


def bar(attempt):
    """운으로 통과할 확률 2.5%를 시장 2개 × 심사 4번 × 다시 도전한 횟수로 나눕니다."""
    return round(100 - 2.5 / len(MARKETS) / len(LOOKS) / attempt, 3)


def fresh(attempt=1, last=""):
    return {"stage": "wait", "attempt": attempt, "looks": [], "last": last, "opened": None, "cash": START,
            "positions": [], "pendings": [], "trades": [], "equity": [], "bench": [], "peak": START, "final": []}


def value(s):
    return s["cash"] + sum(p["qty"] * p["last"] for p in s["positions"])


def half(panel, mkt, date):
    """폭락 경보 중이면 평소의 절반만 삽니다. 전날까지의 지수 종가로 정합니다."""
    for m in crash.WATCH[mkt]:
        c = panel[(panel["mkt"] == m) & (panel["sym"] == BENCH[m]) & (panel["date"] < date)].sort_values("date")["close"].dropna()
        if len(c) and crash.alarms(c)[-1]:
            return crash.SIZE
    return 1.0


def trade_day(s, mkt, date, rows, cfg, size=1.0):
    """하루치 가상 매매. 시가에 사고, 기한이 된 것은 종가에 팝니다."""
    c, kr = cfg["비용"], mkt == "KR"
    buy = c["국내_수수료"] if kr else c["미국_수수료"]
    sell = buy + (c["국내_매도세"] if kr else 0)
    tax = c["국내_배당세"] if kr else c["미국_배당세"]
    for p in s["positions"]:
        r = rows.get(p["sym"])
        if r and r["split"] > 0:
            p["qty"] *= r["split"]
            p["entry"] /= r["split"]
            p["last"] /= r["split"]
        if r and r["dividend"] > 0:
            got = p["qty"] * r["dividend"] * (1 - tax)
            s["cash"] += got
            p["back"] += got
    slot = value(s) / AI["hold"] / AI["picks"] * size
    for q in s["pendings"]:
        r = rows.get(q["sym"])
        amount = min(slot, s["cash"] / (1 + buy))
        if not r or amount < 1000:
            continue
        price = r["open"] * (1 + c["미끄러짐"])
        cost = amount * (1 + buy)
        s["cash"] -= cost
        s["positions"].append({"sym": q["sym"], "name": q["name"], "p": q["p"], "date": date, "entry": price,
                               "qty": amount / price, "cost": cost, "back": 0.0, "bars": 0, "last": price})
    s["pendings"] = []
    for p in list(s["positions"]):
        p["bars"] += 1
        r = rows.get(p["sym"])
        if not r:
            continue                            # 시세가 없으면 다시 나오는 날까지 보유
        p["last"] = r["close"]
        if p["bars"] >= AI["hold"]:
            price = r["close"] * (1 - c["미끄러짐"])
            got = p["qty"] * price * (1 - sell)
            s["cash"] += got
            s["positions"].remove(p)
            pnl = p["back"] + got - p["cost"]
            s["trades"].append({"sym": p["sym"], "name": p["name"], "in": p["date"], "out": date, "p": p["p"],
                                "entry": round(p["entry"], 4), "exit": round(price, 4), "pnl": round(pnl),
                                "pct": round(pnl / p["cost"] * 100, 2)})
    b = rows.get(BENCH[mkt])
    old = s["bench"][-1] if s["bench"] else None
    if b and old and old[2]:
        s["bench"].append([date, old[1] * (b["close"] + b["dividend"] * (1 - tax)) * (b["split"] or 1) / old[2], b["close"]])
    elif old:
        s["bench"].append([date, old[1], old[2] or (b or {}).get("close")])
    now = value(s)
    s["equity"].append([date, round(now)])
    s["peak"] = max(s["peak"], now)


def live_check(s):
    """가상 계좌가 실전 검토 단계로 갈 수 있는지."""
    e, b = [x[1] for x in s["equity"]], [x[1] for x in s["bench"]]
    diff = [e[i] / e[i - 1] - b[i] / b[i - 1] for i in range(1, len(e))]
    sure = proof(diff)[2] if len(diff) >= 20 else None
    peak, mdd = e[0], 0.0
    for v in e:
        peak = max(peak, v)
        mdd = min(mdd, (v / peak - 1) * 100)
    ret, hold = (e[-1] / START - 1) * 100, (b[-1] / START - 1) * 100
    rules = [("기록 기간", len(diff) >= LIVE_DAYS, f"{len(diff)}/{LIVE_DAYS}거래일"),
             ("거래 수", len(s["trades"]) >= LIVE_TRADES, f"{len(s['trades'])}/{LIVE_TRADES}번"),
             ("우연이 아니라는 근거", bool(sure and sure >= LIVE_SURE), "20거래일부터 계산" if sure is None else f"{sure:.1f}% (기준 {LIVE_SURE:g}%)"),
             ("벌었고 그냥 보유보다 나음", ret > max(hold, 0), f"{ret:+.2f}% / 보유 {hold:+.2f}%"),
             ("최대 하락", mdd > MAX_DROP, f"{mdd:.2f}% (한도 {MAX_DROP:g}%)")]
    return [{"name": n, "ok": bool(ok), "note": t} for n, ok, t in rules], len(diff)


def step_market(s, mkt, panel, cfg, log):
    if panel is None or not (panel["mkt"] == mkt).any():
        return
    mine = panel[panel["mkt"] == mkt]
    dates = sorted(mine["date"].unique())
    for n, date in enumerate(dates, 1):
        if date <= s["last"]:
            continue
        known = mine[mine["date"] <= date]      # 그날까지 알 수 있던 자료만 사용
        if s["opened"]:
            today = known[known["date"] == date][["sym", "open", "close", "split", "dividend"]].fillna(0)
            trade_day(s, mkt, date, {r["sym"]: r for r in today.to_dict("records")}, cfg,
                      half(panel, mkt, date) if s["pendings"] else 1.0)
            if s["stage"] == "live" and (value(s) / s["peak"] - 1) * 100 <= MAX_DROP:
                s["stage"] = "stopped"
                log(date, {"mkt": mkt, "event": "중단"}, "최대 하락 한도를 넘어 새 매수를 멈춤")
            rules, days = live_check(s)
            if s["stage"] == "live" and days >= LIVE_DAYS and (days - LIVE_DAYS) % LIVE_STEP == 0:
                ok = all(r["ok"] for r in rules)
                s["final"].append({"date": date, "days": days, "ok": ok})
                log(date, {"mkt": mkt, "event": "최종 심사", "days": days, "ok": ok}, "가상 계좌 최종 심사")
        ready = n - AI["hold"]                  # 결과까지 확인된 날수
        k = len(s["looks"])
        if s["stage"] == "wait" and k < len(LOOKS) and ready >= LOOKS[k]:
            r = walk_forward(dataset(known, mkt, cfg, AI["hold"]))
            need = bar(s["attempt"])
            ok = bool("sure" in r and r["sure"] >= need and r["ai"] > 0)
            s["looks"].append({"date": date, "days": ready, "sure": round(r.get("sure", 0), 2), "need": need,
                               "ai": round(r.get("ai", 0), 3), "base": round(r.get("base", 0), 3), "ok": ok})
            log(date, {"mkt": mkt, "event": "정식 심사", **s["looks"][-1]}, "통과, 가상 계좌 개설" if ok else "통과 못 함")
            if ok:
                b = known[(known["date"] == date) & (known["sym"] == BENCH[mkt])]["close"]
                s |= {"stage": "live", "opened": date, "equity": [[date, START]],
                      "bench": [[date, START, float(b.iloc[0]) if len(b) else None]]}
            elif len(s["looks"]) == len(LOOKS):
                s["stage"] = "failed"
        e = s["equity"]
        rest = len(e) > 1 and (e[-1][1] / e[-2][1] - 1) * 100 <= DAY_LOSS
        if s["stage"] == "live" and not rest:
            d = dataset(known, mkt, cfg, AI["hold"])
            model = fit(d[d["ret"].notna()])
            top = choose(d[d["date"] == date], model) if model else None
            if top is not None:
                s["pendings"] = [{"sym": r["sym"], "name": str(r["name"]), "p": round(float(r["p"]), 3), "date": date}
                                 for r in top.to_dict("records")]
        s["last"] = date


def step(folder, path, cfg):
    """새로 쌓인 날만 처리합니다. 중간에 실패하면 파일을 바꾸지 않아 다음 실행 때 이어집니다."""
    st = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "rules": digest(RULES), "markets": {m: fresh() for m in MARKETS}, "old": []}
    events = []
    if st["rules"] != digest(RULES):            # 설정을 바꾸면 이전 통과는 무효. 처음부터, 더 높은 기준으로 심사
        st["old"].append({m: s for m, s in st["markets"].items() if s["looks"]})
        st["markets"] = {m: fresh(s["attempt"] + bool(s["looks"]), s["last"]) for m, s in st["markets"].items()}
        st["rules"] = digest(RULES)
    panel = load(folder)
    for m, s in st["markets"].items():
        step_market(s, m, panel, cfg, lambda *e: events.append(e))
    for date, content, note in events:
        journal(folder / "journal.jsonl", date, "ai_book", content, note)
    path.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    return view(st, panel)


def view(st, panel=None):
    out = []
    for m, s in st["markets"].items():
        n = 0 if panel is None else max(panel[panel["mkt"] == m]["date"].nunique() - AI["hold"], 0)
        x = {"mkt": m, "name": MARKETS[m] + " AI", "stage": s["stage"], "looks": s["looks"], "days": n,
             "goal": LOOKS[min(len(s["looks"]), len(LOOKS) - 1)], "need": bar(s["attempt"])}
        if s["opened"]:
            rules, days = live_check(s)
            x |= {"opened": s["opened"], "equity": s["equity"], "bench": [[d, round(v)] for d, v, _ in s["bench"]],
                  "start": START, "trades": s["trades"][::-1][:100], "count": len(s["trades"]), "pendings": s["pendings"],
                  "positions": [{**{k: p[k] for k in ("sym", "name", "date", "entry", "last", "bars", "p")},
                                 "pct": round(((p["back"] + p["qty"] * p["last"]) / p["cost"] - 1) * 100, 2)} for p in s["positions"]],
                  "rules": rules, "live_days": days, "final": s["final"]}
        x["text"] = say(x)
        out.append(x)
    return out


def say(x):
    if x["stage"] == "wait":
        t = f"자료 모으는 중 {min(x['days'], x['goal'])}/{x['goal']}거래일"
        return t + (f". 지난 심사 {len(x['looks'])}번은 통과 못 함" if x["looks"] else ". 채우면 첫 심사")
    if x["stage"] == "failed":
        return f"정식 심사 {len(LOOKS)}번을 모두 통과 못 함. 가상 계좌를 열지 않고 방법을 다시 설계해야 함"
    if x["stage"] == "stopped":
        return f"최대 하락 {MAX_DROP:g}%를 넘어 새 매수를 멈춤. 원인 확인 필요"
    if x["final"] and x["final"][-1]["ok"]:
        return "최종 심사 통과. 신호만 받아 직접 주문하는 단계 검토"
    return f"가상 매매 중, 조건 {sum(r['ok'] for r in x['rules'])}/5 통과"


def markdown(rows):
    md = ["### 다섯 번째 계좌 · 종목 고르는 AI (가상)", ""]
    for x in rows:
        md.append(f"- **{x['name']}**: {x['text']}")
        for k in x["looks"]:
            md.append(f"  - {k['date']} 심사: 근거 {k['sure']}% / 기준 {k['need']}% → {'통과' if k['ok'] else '통과 못 함'}")
        if "equity" in x:
            md.append(f"  - 평가 금액 {x['equity'][-1][1]:,}원 (시작 {x['start']:,}원), 그냥 보유 {x['bench'][-1][1]:,}원, 끝난 거래 {x['count']}번")
            md += [f"  - {r['name']}: {r['note']} {'통과' if r['ok'] else '아직'}" for r in x["rules"]]
            if x["pendings"]:
                md.append("  - 다음 거래일 가상 매수: " + ", ".join(q["name"] for q in x["pendings"]))
    return md + ["", "실제 주문은 하지 않습니다. 심사를 통과해도 앞으로의 수익이 보장되지는 않습니다."]
