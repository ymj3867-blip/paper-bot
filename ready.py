"""실전 준비도: 미리 정한 다섯 조건을 얼마나 채웠는지. 앞으로 돈을 벌 확률이 아닙니다."""
import numpy as np
from engine import BOOKS

NEED_DAYS, NEED_TRADES, MIN_TRADES = 100, 100, 30
NEED_LUCK, MAX_DROP = 97.5, -10.0  # 네 방식 중 고르는 만큼 흔히 쓰는 95%보다 엄격하게


def not_luck(trades, rounds=4000):
    """거래한 날을 무작위로 다시 뽑아 평균 손익비가 0보다 큰 비율(%). 같은 날 거래는 한 묶음으로 봅니다."""
    by_day = {}
    for t in trades:
        by_day.setdefault(t["in"][:10], []).append(t["R"])
    if len(trades) < MIN_TRADES or len(by_day) < 10:
        return None
    total = np.array([sum(x) for x in by_day.values()], float)
    pick = np.random.default_rng(0).integers(0, len(total), (rounds, len(total)))
    return round(float((total[pick].sum(axis=1) > 0).mean() * 100), 1)


def check(books, stats, days, bench_ret):
    out = []
    for key, meta in BOOKS.items():
        t = [x for x in books[key]["trades"] if x["kind"] != "core"]
        s, luck, enough = stats[key], not_luck(t), len(t) >= MIN_TRADES
        wait = f"거래 {MIN_TRADES}번부터 판단"
        beat = None if bench_ret is None else s["ret"] - bench_ret
        rules = [
            ("기록 기간", days >= NEED_DAYS, min(days / NEED_DAYS, 1), f"{min(days, NEED_DAYS)}/{NEED_DAYS}거래일"),
            ("거래 수", len(t) >= NEED_TRADES, min(len(t) / NEED_TRADES, 1), f"{len(t)}/{NEED_TRADES}번"),
            ("우연이 아니라는 근거", bool(luck and luck >= NEED_LUCK), None,
             wait if luck is None else f"{luck}% (기준 {NEED_LUCK}%)"),
            ("그냥 보유보다 나음", bool(enough and beat is not None and beat > 0), None,
             "비교할 시세 없음" if beat is None else f"{beat:+.2f}%p" + ("" if enough else f" · {wait}")),
            ("최대 하락", bool(enough and s["mdd"] > MAX_DROP), None,
             f"{s['mdd']:.2f}% (한도 {MAX_DROP:.0f}%)" + ("" if enough else f" · {wait}")),
        ]
        score = sum(20 * (part if part is not None else float(ok)) for _, ok, part, _ in rules)
        passed = sum(bool(ok) for _, ok, _, _ in rules)
        out.append({"key": key, "name": meta["name"], "score": int(score), "passed": passed, "luck": luck,
                    "verdict": "신호만 받아 직접 주문하는 단계 검토" if passed == 5 else "아직 실전 불가" if enough else f"판단 보류 (거래 {len(t)}/{MIN_TRADES}번)",
                    "rules": [{"name": n, "ok": bool(ok), "note": x} for n, ok, _, x in rules]})
    return out


def markdown(ready):
    md = ["### 실전 준비도", "", "| 방식 | 준비도 | 통과한 조건 | 우연이 아니라는 근거 | 판단 |", "|---|---:|---:|---:|---|"]
    md += [f"| {r['name']} | {r['score']}% | {r['passed']}/5 | {'아직 계산 불가' if r['luck'] is None else str(r['luck']) + '%'} | {r['verdict']} |" for r in ready]
    return md + ["", "준비도는 정해 둔 조건을 채운 정도입니다. 실전에서 돈을 벌 확률이 아닙니다."]
