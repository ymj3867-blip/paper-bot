"""하루 손실 한도 비교. 네 방식을 한도만 다르게 복제해서 나란히 돌립니다. 나머지 규칙은 모두 같습니다."""
import copy
from engine import BOOKS, stats

MAIN, OTHER = "하루_최대_손실_비율", "비교할_하루_손실_비율"


def start(cfg, state):
    """비교용 계좌가 없거나 한도를 바꿨으면, 지금 계좌를 그대로 복사해서 같은 출발선에 세웁니다."""
    pair = [cfg["위험관리"].get(MAIN, 0.03), cfg["위험관리"].get(OTHER)]
    if not pair[1]:
        state.pop("twin", None)
        return cfg, None
    twin = state.get("twin")
    if not twin or twin["pair"] != pair:
        for b in state["books"].values():
            b["blocked"] = []
        first = {k: b["equity"][-1][0] if b["equity"] else None for k, b in state["books"].items()}
        twin = state["twin"] = {"pair": pair, "since": max((d for d in first.values() if d), default=None),
                                "books": copy.deepcopy(state["books"])}
        for b in twin["books"].values():
            b["feed"] = []
    other = copy.deepcopy(cfg)
    other["위험관리"][MAIN] = pair[1]
    return other, twin["books"]


def side(book, limit, begin, since):
    s, before, worst = stats(book, begin), begin, 0.0
    for d, v in book["equity"]:
        if not since or d > since:
            worst = min(worst, (v / before - 1) * 100)
        before = v
    return {"limit": limit, "active": s["active"], "ret": s["ret"], "mdd": s["mdd"], "trades": s["trades"],
            "worst": round(worst, 2), "blocked": len(book.get("blocked", []))}


def compare(cfg, state, begin):
    twin = state.get("twin")
    if not twin:
        return None
    a, b = twin["pair"]
    rows = [{"key": k, "name": BOOKS[k]["name"], "sides": [side(state["books"][k], a, begin, twin["since"]),
                                                             side(twin["books"][k], b, begin, twin["since"])]} for k in BOOKS]
    n = sum(s["blocked"] for r in rows for s in r["sides"])
    say = ("아직 한도 때문에 막힌 매수가 없어요. 막힌 적이 없으면 두 결과는 똑같은 게 정상입니다." if not n else
           f"한도 때문에 막은 매수가 모두 {n}번이에요. 막은 횟수가 적으면 차이는 우연일 수 있습니다.")
    return {"pair": twin["pair"], "since": twin["since"], "rows": rows, "say": say}


def markdown(v):
    if not v:
        return []
    md = [f"### 하루 손실 한도 비교 ({v['pair'][0]:.1%} / {v['pair'][1]:.1%})", "", v["say"], "",
          "| 방식 | 한도 | 매매 손익 | 최악의 날 | 최대 하락 | 거래 | 막은 매수 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for r in v["rows"]:
        for i, s in enumerate(r["sides"]):
            md.append(f"| {'' if i else r['name']} | {s['limit']:.1%} | {s['active']:+,}원 | {s['worst']:.2f}% | {s['mdd']:.2f}% | {s['trades']}회 | {s['blocked']}번 |")
    return md
