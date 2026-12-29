"""한눈에 비교: 돌아가는 계좌를 모두 같은 날, 같은 0%에서 출발시켜 지수와 견줍니다. 매매에는 영향을 주지 않습니다."""
import numpy as np
from engine import BOOKS, Costs

KR, US, UNIT, NEED_TRADES = "069500", "VOO", 20_000_000, 30
LOOKS = [100, 150, 200, 247]                    # 이날에만 운 검사. 매일 들여다보면 언젠가는 우연히 통과하므로
BAR = 100 - 5 / len(LOOKS)                      # 네 번 다 합쳐 운으로 통과할 확률을 5% 아래로


def luck(gaps, block=10, rounds=4000):
    """gaps: 날짜 × 계좌, 지수보다 더 번 비율. 계좌마다 '운 좋은 1등이 아니라는 근거'(%).

    모두 실력이 0이라고 놓고(평균을 빼고) 열흘씩 묶어 무작위로 다시 뽑아 1등의 성적을 4,000번 만듭니다.
    그 가짜 1등들을 몇 %나 이겼는지 셉니다. 계좌가 많을수록 가짜 1등도 세져서 저절로 엄격해집니다."""
    x = np.asarray(gaps, float)
    n = len(x)
    start = np.random.default_rng(0).integers(0, n, (rounds, -(-n // block)))
    pick = ((start[:, :, None] + np.arange(block)) % n).reshape(rounds, -1)[:, :n]
    mean = x.mean(axis=0)
    def score(y, m):                            # 평균 ÷ 열흘 묶음으로 잰 오차
        k = n // block
        b = y[..., :k * block, :].reshape(*y.shape[:-2], k, block, y.shape[-1]).mean(axis=-2)
        return m / np.maximum(b.std(axis=-2, ddof=1) / k ** 0.5, 1e-9)
    fake = np.concatenate([score(x[p] - mean, x[p].mean(axis=1) - mean).max(axis=1) for p in np.array_split(pick, 20)])
    return [round(float((fake < z).mean() * 100), 1) for z in score(x, mean)]


def grow(cfg, b, mkt, begin, date, fx):
    """begin 종가에 산 지수 ETF가 date 종가에 몇 배가 됐는지. 세금 뗀 배당 포함."""
    a, z = (int(b.idx.searchsorted(d, side="right")) - 1 for d in (begin, date))
    div = b.df["Dividends"].to_numpy(float)[a + 1:z + 1].sum() * (1 - Costs(cfg, mkt).div_tax) if "Dividends" in b.df else 0
    return (b.c[z] + div) / b.c[a] * (fx(date) / fx(begin) if mkt == "US" else 1)


def index(cfg, data, base, last, fx):
    kr, us = grow(cfg, data[KR], "KR", base["KR"], last["KR"], fx), grow(cfg, data[US], "US", base["US"], last["US"], fx)
    return {"both": (kr + us) / 2, "kr": kr}


def accounts(state, v):
    """이름, 날짜별 금액, 끝난 거래 수, 매매 손익."""
    out = {k: (m["name"], state["books"][k]["equity"], v["books"][k]["stats"]["trades"], v["books"][k]["stats"]["active"], "both")
           for k, m in BOOKS.items()}
    a = state["long"]
    out["long"] = ("국내 장기", [x[:2] for x in a["equity"]], sum("매도" in x["act"] for x in a["log"]), None, "kr")
    if v.get("mix"):
        out["mix"] = ("80:20", v["mix"]["equity"], v["mix"]["swing"]["trades"], None, "both")
    if v.get("trend"):
        out["trend"] = ("지수 추세", v["trend"]["equity"], sum(x["act"] == "매도" for x in state["trend"]["log"]), None, "both")
    for k, name in (("wall", "월가 5인"), ("vwap", "영상 방법")):
        if v.get(k):
            out[k] = (name, v[k]["equity"], v[k]["trades"], None, "both")
    return out


def build(cfg, state, v, data, fx):
    last, acc = state["last"], accounts(state, v)
    c = state.get("compare")
    if not c or any(k not in c["base"] for k in acc):
        if any(s not in data or last[m] not in data[s].pos for m, s in (("KR", KR), ("US", US))):
            if not c:
                return None  # 지수 시세가 아직 안 들어왔으면 다음 실행 때 출발
        else:
            c = state.setdefault("compare", {"since": last["KR"], "last": dict(last), "base": {}})
            for k, (_, e, n, act, _) in acc.items():  # 나중에 켠 계좌는 켠 날부터 따로 셈
                c["base"].setdefault(k, {"money": e[-1][1] if e else UNIT, "n": n, "act": act, "since": last["KR"], "last": dict(last)})
    acc = {k: x for k, x in acc.items() if k in c["base"]}
    since = c["since"]
    days = sorted({d for _, e, *_ in acc.values() for d, _ in e if d > since} | {d for d in data[KR].idx if since < d <= last["KR"]})
    pct = lambda x: round((x - 1) * 100, 2)
    rows, n_days = [], len([d for d in days if d in data[KR].pos])
    for k, (name, e, n, act, kind) in acc.items():
        z = c["base"][k]
        money, n0, act0, begin, now = z["money"], z["n"], z["act"], z["since"], index(cfg, data, z["last"], last, fx)
        path = [[begin, UNIT]] + [[d, round(x / money * UNIT)] for d, x in e if d > begin]
        ret = e[-1][1] / money if e else 1.0
        peak, drop = 1.0, 0.0
        for x in [p[1] / UNIT for p in path] + [ret]:
            peak = max(peak, x)
            drop = min(drop, x / peak - 1)
        if k == "long":
            held = sum(p["qty"] > 0 for p in state["long"]["stocks"])
            say = f"{held}종목 보유, 나머지는 현금" if state["long"]["since"] else "아직 안 삼. 200일선 위 종목 5개를 기다리는 중"
            enough = bool(state["long"]["since"])
        else:
            say = f"끝난 거래 {n - n0}번" + ("" if act is None else f" · 매매 손익 {act - act0:+,}원") + (f" · {begin}부터" if begin != since else "")
            enough = n - n0 >= NEED_TRADES or k in ("mix", "trend", "wall")
        if k in state["books"]:
            cash = sum(state["books"][k]["cash"].values()) / v["books"][k]["stats"]["equity"]
        elif k == "long":
            cash = 1 - sum(p["qty"] * p["last"] for p in state["long"]["stocks"]) / (e[-1][1] if e else UNIT)
        else:
            cash = 1 - v[k]["stock"] / v[k]["now"]
        rows.append({"key": k, "cash": round(min(max(cash, 0), 1) * 100), "name": name, "ret": pct(ret), "index": pct(now[kind]), "gap": round(pct(ret) - pct(now[kind]), 2),
                     "kind": "코스피200" if kind == "kr" else "지수 반반", "mdd": round(drop * 100, 2), "say": say, "enough": enough, "path": path})
    now = index(cfg, data, c["last"], last, fx)
    rows.sort(key=lambda r: -r["gap"])
    at = lambda d: index(cfg, data, c["last"], {m: max(min(d, last[m]), c["last"][m]) for m in last}, fx)
    ix = {d: at(d) for d in days}
    line = [[since, UNIT]] + [[d, round(UNIT * ix[d]["both"])] for d in days]
    tests = c.setdefault("tests", [])
    dates = [since] + [d for d in days if d in data[KR].pos]
    for look in [x for x in LOOKS if x <= n_days and x > (tests[-1]["look"] if tests else 0)]:
        until = dates[:look + 1]                               # 며칠 밀려도 정해 둔 날까지의 기록만 봄
        fair = [r for r in sorted(rows, key=lambda r: r["key"]) if r["path"][0][0] == since]   # 같은 날 출발한 계좌끼리만
        def daily(points):
            known, out = dict(points), []
            for d in until:
                out.append(known.get(d, out[-1] if out else UNIT))
            return np.diff(np.log(out))
        base = {t: daily([[since, 1.0]] + [[d, x[t]] for d, x in ix.items()]) for t in ("both", "kr")}
        mine = {r["key"]: daily(r["path"]) for r in fair}
        sure = luck(np.column_stack([mine[r["key"]] - base["kr" if r["key"] == "long" else "both"] for r in fair]))
        # 지수가 빠질 때 현금만 들고 있어도 지수는 이기므로, 실제로 돈도 벌었어야 통과
        tests.append({"look": look, "date": until[-1], "sure": {r["key"]: x for r, x in zip(fair, sure)},
                      "ok": [r["key"] for r, x in zip(fair, sure) if x >= BAR and r["enough"] and mine[r["key"]].sum() > 0]})
    ok = tests[-1]["ok"] if tests else []
    for r in rows:
        r["sure"], r["ok"] = tests[-1]["sure"].get(r["key"]) if tests else None, r["key"] in ok
    nxt = next((x for x in LOOKS if x > n_days), None)
    later = f" 다음 검사는 {nxt}거래일째예요." if nxt else ""
    if not tests:
        text = f"아직 1등은 없어요. 지금 순위는 운일 수 있어요. {LOOKS[0]}거래일째에 첫 운 검사를 해요 (지금 {n_days}일)."
    elif not ok:
        text = f"{tests[-1]['look']}거래일 운 검사를 통과한 계좌가 없어요. 지금 1등은 운일 수 있어요.{later}"
    else:
        text = f"{tests[-1]['look']}거래일 운 검사 통과: {', '.join(r['name'] for r in rows if r['ok'])}. 앞으로도 번다는 보장은 아니에요.{later}"
    return {"since": since, "days": n_days, "unit": UNIT, "rows": rows, "both": pct(now["both"]), "kr": pct(now["kr"]), "line": line, "text": text}


def markdown(v):
    if not v:
        return ["### 한눈에 비교", "", "- 지수 시세가 들어오면 다음 실행부터 비교를 시작합니다"]
    md = [f"### 한눈에 비교 ({v['since']} 종가부터, 모두 0%에서 출발)", "", v["text"], "",
          "| 계좌 | 수익률 | 지수 | 지수와 차이 | 최대 하락 | 현금 | 운 검사 |", "|---|---:|---:|---:|---:|---:|---|"]
    md += [f"| {r['name']} | {r['ret']:+.2f}% | {r['index']:+.2f}% | **{r['gap']:+.2f}%p** | {r['mdd']:.2f}% | {r['cash']}% | {'검사 전' if r['sure'] is None else '통과' if r['ok'] else '통과 못 함'} |" for r in v["rows"]]
    return md + [""] + [f"- {r['name']}: {r['say']}" for r in v["rows"]] + ["", "국내 장기는 코스피200과, 나머지는 코스피200과 S&P500을 반반 산 것과 견줍니다."]
