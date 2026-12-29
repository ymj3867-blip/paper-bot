"""쌓인 기록으로 배우고 검증합니다. 네 방식의 매매에는 연결돼 있지 않습니다.
정식 심사를 통과한 AI만 ai_book.py의 가상 계좌에서 사고팝니다.

공개 스킬 5개의 방법을 이 봇의 기록에 맞게 새로 짠 것입니다.
1) 필요한 거래 수   forward-test-designer        (tradermonty/claude-trading-skills)
2) 연구 일지        strategy-research-journal    (tradermonty/claude-trading-skills)
3) 규칙별 효과      strategy-ablation-analyzer   (tradermonty/claude-trading-skills)
4) 앞으로 걷기 검증 walk-forward-validation      (agiprolabs/claude-trading-skills)
5) 신호 분류 AI     signal-classification        (agiprolabs/claude-trading-skills)

python learn.py   지금까지의 기록으로 결과만 출력
"""
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from engine import BOOKS

ROOT = Path(__file__).parent
EFFECT = 0.2                    # 이 정도(손절폭의 0.2배)는 벌어야 의미 있다고 미리 정한 값
MIN_TRADES, MIN_DAYS = 30, 20   # 이보다 적으면 숫자를 내지 않음
FILTERS = {"RSI 70 이하일 때만": lambda d: d["rsi14"] <= 70,
           "시장이 20일선 위일 때만": lambda d: d["market_up"] == 1,
           "거래량이 평소 이상일 때만": lambda d: d["vol_ratio20"] >= 1}
AI = {"hold": 5, "train": 60, "test": 10, "min_folds": 4, "picks": 3, "prob": 0.55, "seed": 0}
FEATURES = ["gap", "ret1", "ret5", "ret20", "ret60", "rsi14", "atr_pct", "vs_ema20", "vs_sma50", "ema20_slope5",
            "vol_ratio20", "from_high250", "market_up", "hoffman_on", "jeafx_on"]


def proof(by_day, block=10):
    """평균이 0보다 크다는 근거(%)와 95% 구간. 보유 기간이 겹치는 날은 서로 닮아서 10일씩 묶어 따집니다."""
    from scipy.stats import t
    x = np.asarray(by_day, float)
    b = np.array([y.mean() for y in np.array_split(x, max(2, len(x) // block))])
    se = b.std(ddof=1) / np.sqrt(len(b))
    if se == 0:
        return float(x.mean()), float(x.mean()), 50.0
    w = t.ppf(0.975, len(b) - 1) * se
    return float(b.mean() - w), float(b.mean() + w), float(t.cdf(b.mean() / se, len(b) - 1) * 100)


# 1) 필요한 거래 수 -----------------------------------------------------------
def needed(trades):
    """같은 날 거래는 한 묶음으로 보고, 의미 있는 효과를 80% 확률로 알아채려면 며칠이 필요한지."""
    day = {}
    for t in trades:
        if t["kind"] != "core":
            day.setdefault(t["in"][:10], []).append(t["R"])
    have = len(day)
    if have < MIN_DAYS:
        return {"have": have, "need": None}
    sd = np.std([np.mean(x) for x in day.values()], ddof=1)
    return {"have": have, "need": max(MIN_DAYS, int(np.ceil(((1.96 + 0.8416) * sd / EFFECT) ** 2)))}


# 2) 연구 일지 ----------------------------------------------------------------
def read_journal(path):
    """앞줄의 지문을 이어 붙여서, 누가 과거 줄을 고치면 알 수 있게 합니다."""
    out, prev = [], ""
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        e = json.loads(line)
        h = e.pop("hash")
        if e["prev"] != prev or digest(e) != h:
            raise ValueError("연구 일지가 중간에 바뀌었어요")
        out.append(e)
        prev = h
    return out, prev


def digest(x):
    return hashlib.sha256(json.dumps(x, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def journal(path, date, kind, content, note):
    """새 내용일 때만 한 줄 추가합니다. 지우거나 고치지 않습니다."""
    events, prev = read_journal(path)
    same = [e["content"] for e in events if e["kind"] == kind]
    if content in (same if kind == "trial" else same[-1:]):
        return False
    e = {"date": date, "kind": kind, "content": content, "note": note, "prev": prev}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**e, "hash": digest(e)}, ensure_ascii=False) + "\n")
    return True


# 3) 규칙별 효과 --------------------------------------------------------------
def load(folder):
    files = sorted(folder.glob("daily_*.csv"))
    if not files:
        return None
    d = pd.concat([pd.read_csv(f, dtype={"sym": str}) for f in files], ignore_index=True)
    return d.sort_values(["sym", "date"]).reset_index(drop=True)


def ablation(books, daily):
    """매수 직전 거래일의 수치로 걸렀다면 거래당 평균이 얼마나 달랐을지. 빈자리에 샀을 다른 종목은 계산하지 않습니다."""
    out = []
    if daily is None:
        return out
    by = {s: g for s, g in daily.groupby("sym")}
    for key in BOOKS:
        rows = []
        for t in books[key]["trades"]:
            g = by.get(t["sym"])
            if t["kind"] == "core" or g is None:
                continue
            past = g[g["date"] < t["in"][:10]]
            if len(past):
                rows.append({**past.iloc[-1].to_dict(), "R": t["R"], "day": t["in"][:10]})
        if len(rows) < MIN_TRADES:
            continue
        d = pd.DataFrame(rows)
        for name, rule in FILTERS.items():
            keep = rule(d)
            if keep.sum() < 10 or (~keep).sum() < 10 or d["day"].nunique() < MIN_DAYS:
                continue
            # 거른 뒤 평균 - 거르기 전 평균. 날짜 묶음으로 다시 뽑아 구간 계산
            days = [(g["R"].sum(), len(g), g["R"][keep[g.index]].sum(), int(keep[g.index].sum()))
                    for _, g in d.groupby("day")]
            a = np.array(days, float)
            r = np.random.default_rng(0)
            s = a[r.integers(0, len(a), (4000, len(a)))].sum(axis=1)
            s = s[s[:, 3] > 0]
            diff = s[:, 2] / s[:, 3] - s[:, 0] / s[:, 1]
            level = 2.5 / len(FILTERS)            # 여러 규칙을 한꺼번에 보는 만큼 엄격하게
            lo, hi = np.percentile(diff, [level, 100 - level])
            out.append({"book": key, "filter": name, "all": len(d), "kept": int(keep.sum()),
                        "diff": float(d["R"][keep].mean() - d["R"].mean()), "lo": float(lo), "hi": float(hi)})
    return out


# 4)+5) 앞으로 걷기 검증과 신호 분류 AI ----------------------------------------
def dataset(daily, mkt, cfg, hold):
    """그날 종가까지의 수치 → 다음 거래일 시가에 사서 hold거래일째 종가에 판 결과(비용 뺀 수익률)."""
    d = daily[(daily["mkt"] == mkt) & ~daily["sym"].isin(["069500"])].copy()
    cal = {x: i for i, x in enumerate(sorted(d["date"].unique()))}
    d["day"] = d["date"].map(cal)
    d["hoffman_on"], d["jeafx_on"] = d["hoffman_type"].notna().astype(int), d["jeafx_type"].notna().astype(int)
    c = cfg["비용"]
    fee = 2 * c["미끄러짐"] + (2 * c["국내_수수료"] + c["국내_매도세"] if mkt == "KR" else 2 * c["미국_수수료"])
    parts = []
    for _, g in d.groupby("sym"):
        g = g.sort_values("day").copy()
        split = g["split"].fillna(0).where(lambda x: x > 0, 1.0)
        total = split.cumprod()                      # 분할 뒤 가격을 분할 전 기준으로 되돌림
        o, cl = g["open"] * total, g["close"] * total
        g["ret"] = cl.shift(-hold) / o.shift(-1) - 1 - fee
        g.loc[(g["day"].shift(-hold) - g["day"]) != hold, "ret"] = np.nan   # 중간에 기록이 빠진 구간은 제외
        parts.append(g)
    return pd.concat(parts).sort_values(["day", "sym"]) if parts else d.assign(ret=np.nan)


def folds(n_days, a=AI):
    """날짜로 나눕니다. 학습 정답이 시험 기간과 겹치지 않도록 사이를 hold일만큼 비웁니다."""
    start = a["train"] + a["hold"]
    while start + a["test"] <= n_days:
        yield range(0, start - a["hold"]), range(start, start + a["test"])
        start += a["test"]


def fit(x, a=AI):
    from sklearn.ensemble import HistGradientBoostingClassifier
    if (x["ret"] > 0).nunique() < 2:
        return None
    m = HistGradientBoostingClassifier(max_iter=80, max_depth=3, learning_rate=0.05, min_samples_leaf=40,
                                       l2_regularization=1.0, early_stopping=False, random_state=a["seed"])
    return m.fit(x[FEATURES].astype(float), x["ret"] > 0)


def choose(y, model, a=AI):
    """오를 확률이 기준을 넘는 종목 중 날마다 상위 몇 개. 심사와 가상 매매가 같은 함수를 씁니다."""
    if y.empty:
        return y.assign(p=[])
    y = y.assign(p=model.predict_proba(y[FEATURES].astype(float))[:, 1])
    return y[y["p"] >= a["prob"]].sort_values(["p", "sym"], ascending=[False, True]).groupby("day").head(a["picks"])


def walk_forward(d, a=AI):
    d = d[d["ret"].notna()]
    n = int(d["day"].max()) + 1 if len(d) else 0
    plan = list(folds(n, a))
    need = a["train"] + a["hold"] + a["test"] * a["min_folds"]
    if len(plan) < a["min_folds"]:
        return {"days": n, "need": need}
    got, tops = [], []
    for tr, te in plan:
        x, y = d[d["day"].isin(tr)], d[d["day"].isin(te)]
        m = fit(x, a)
        if m is None or y.empty:
            continue
        got.append(y)
        tops.append(choose(y, m, a))
    if not got:
        return {"days": n, "need": need}
    t, top = pd.concat(got), pd.concat(tops)
    days = sorted(t["day"].unique())
    base = t.groupby("day")["ret"].mean().reindex(days)
    pick = top.groupby("day")["ret"].mean().reindex(days).fillna(0.0)   # 고를 게 없으면 현금
    lo, hi, sure = proof((pick - base).to_numpy())
    return {"days": n, "need": need, "tested": len(days), "picks": len(top), "ai": float(pick.mean() * 100),
            "base": float(base.mean() * 100), "lo": lo * 100, "hi": hi * 100, "sure": sure}


# 모으기 ----------------------------------------------------------------------
def analyse(folder, books, cfg, date=None):
    """date를 주면 일지에도 적습니다."""
    daily, path = load(folder), folder / "journal.jsonl"
    if date:
        rules = {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()[:16]
                 for f in ("strategies.py", "engine.py", "config.json")}
        journal(path, date, "rules", rules, "매매 규칙 파일이 새로 생기거나 바뀜")
    ai = {}
    for mkt in ("KR", "US"):
        ai[mkt] = (walk_forward(dataset(daily, mkt, cfg, AI["hold"])) if daily is not None and (daily["mkt"] == mkt).any()
                   else {"days": 0, "need": AI["train"] + AI["hold"] + AI["test"] * AI["min_folds"]})
        if date and "sure" in ai[mkt]:
            journal(path, date, "trial", {"mkt": mkt, **AI, "features": FEATURES}, "새 설정으로 AI를 시험함")
    trials = sum(e["kind"] == "trial" for e in read_journal(path)[0])
    out = {"needed": {k: needed(books[k]["trades"]) for k in BOOKS}, "ablation": ablation(books, daily),
           "ai": ai, "trials": trials}
    return out


def markdown(r):
    md = ["### 학습 진행", "", "**믿을 만한 결론까지 필요한 매매일**"]
    for k, x in r["needed"].items():
        md.append(f"- {BOOKS[k]['name']}: " + (f"{x['have']}일 / 약 {x['need']}일 필요" if x["need"]
                  else f"{x['have']}일 (매매한 날이 {MIN_DAYS}일 쌓이면 계산)"))
    md += ["", "**규칙을 더했다면**"]
    if not r["ablation"]:
        md.append(f"- 아직 비교 불가 (방식마다 거래 {MIN_TRADES}번, 매매일 {MIN_DAYS}일부터)")
    for x in r["ablation"]:
        say = "도움 가능성" if x["lo"] > 0 else "오히려 손해" if x["hi"] < 0 else "차이 불분명"
        md.append(f"- {BOOKS[x['book']]['name']} · {x['filter']}: 거래당 {x['diff']:+.2f}R "
                  f"({x['lo']:+.2f}~{x['hi']:+.2f}), {x['all']}번 → {x['kept']}번, {say}")
    md += ["", "**종목 고르는 AI (모의 시험, 매매에 쓰지 않음)**"]
    for m, x in r["ai"].items():
        name = "국내" if m == "KR" else "미국"
        if "sure" not in x:
            md.append(f"- {name}: 학습 자료 {x['days']}/{x['need']}거래일")
            continue
        md.append(f"- {name}: AI가 고른 종목 {x['ai']:+.2f}%, 전체 평균 {x['base']:+.2f}% (5거래일 보유, 비용 뺌). "
                  f"더 나을 근거 {x['sure']:.1f}% (참고용, 통과 여부는 정식 심사에서 결정)")
    return md + ["", f"지금까지 시험한 AI 설정 {r['trials']}개. 설정을 바꿔 다시 도전할 때마다 정식 심사 기준이 올라갑니다."]


if __name__ == "__main__":
    st = json.loads((ROOT / "data/state.json").read_text(encoding="utf-8"))
    print("\n".join(markdown(analyse(ROOT / "data/learn", st["books"],
                                     json.loads((ROOT / "config.json").read_text(encoding="utf-8"))))))
