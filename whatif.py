"""미리 해 보는 계산 두 가지. 보여 주기만 하고 매매 결정에는 쓰지 않습니다.

1. 최악의 날: 들고 있는 주식이 하루에 8%, 15% 빠지면 계좌가 얼마나 줄어드나
2. 1만 번 재현: 그 종목의 최근 1년 하루 움직임을 무작위로 이어 붙여 20거래일을 1만 번 만들고, 목표와 손절 중 어디에 먼저 닿는지 셉니다.
"""
import zlib
import numpy as np

LEVER = {"QLD": 2}


def worst_day(accounts):
    """accounts: [(이름, 총액, [(종목, 평가액)])]"""
    out = []
    for name, total, held in accounts:
        base = sum(v * LEVER.get(s, 1) for s, v in held)
        out.append({"name": name, "total": round(total), "stock": round(sum(v for _, v in held) / total * 100) if total else 0,
                    "drops": [{"down": d, "won": round(-base * d / 100), "pct": round(-base * d / total, 2) if total else 0} for d in (8, 15)]})
    return out


def replay(b, entry, stop, goal, days=20, n=10_000):
    """[목표 먼저 %, 손절 먼저 %, 둘 다 아님 %]. 같은 날 둘 다 닿으면 손절로 셉니다. 자료가 120일보다 적으면 None."""
    c = np.asarray(b.c[-251:], float)
    if len(c) < 121 or not stop < entry < goal:
        return None
    h, l, r = (np.asarray(x[-250:], float)[-(len(c) - 1):] / c[:-1] for x in (b.h, b.l, b.c))
    pick = np.random.default_rng(zlib.crc32(f"{b.idx[-1]}{entry:.4f}".encode())).integers(0, len(r), (n, days))
    start = entry * np.cumprod(np.hstack([np.ones((n, 1)), r[pick]]), axis=1)[:, :-1]
    low, high = start * l[pick] <= stop, start * h[pick] >= goal
    first = lambda hit: np.where(hit.any(1), hit.argmax(1), days)
    a, z = first(high), first(low)
    win, lose = float((a < z).mean()), float(((z <= a) & (z < days)).mean())
    return [round(win * 100), round(lose * 100), 100 - round(win * 100) - round(lose * 100)]
