"""일간·주간 계획표와 진행상황을 만듭니다. 봇이 실제로 하기로 정해 둔 일만 적습니다."""
from datetime import timedelta
import pandas as pd
from engine import BOOKS, leaders, won

GOAL_DAYS, GOAL_TRADES = 247, 30  # 2026-12-29부터 2027년 말까지 약 1년
DAY = "월화수목금토일"
WEEKS = [
    ("제대로 돌아가는지 확인", ["매일 아침 보고가 오는지 보기", "과거 시험 한 번 돌리기", "네 방식의 매수·매도 규칙 차이 읽기"]),
    ("매수 근거 익히기", ["매수 대기 종목 차트를 먼저 보고 나라면 살지 적기", "봇의 근거와 내 생각 비교하기"]),
    ("손실 원인 모으기", ["손실 거래마다 '손실 분류' 읽기", "가장 자주 나온 원인 하나 고르기"]),
    ("중간 점검", ["네 방식의 매매 손익, 평균 손익비, 최대 하락 비교", "거래 수가 적은 방식은 판단 미루기", "규칙은 바꾸지 않고 그대로 두기"]),
    ("시장이 바뀔 때 보기", ["오르는 날과 내리는 날에 어느 방식이 강한지 보기", "그냥 보유한 것과 비교하기"]),
    ("비용 확인하기", ["단타에서 수수료와 세금이 얼마나 나가는지 보기", "스윙과 단타 성적 따로 비교하기"]),
    ("한 달 전과 비교하기", ["첫 달 1등이 둘째 달에도 1등인지 보기", "자주 나온 손실 원인이 그대로인지 보기"]),
    ("분석 준비", ["네 방식 비교", "분석 때 물어볼 것 적기"]),
]
# 9주차부터는 네 가지 점검을 돌아가며 반복
LATER = [
    ("손실 원인 점검", ["최근 손실 거래의 원인 세 가지 고르기", "지난달과 달라졌는지 보기"]),
    ("시장 흐름 점검", ["오르는 장과 내리는 장에서 어느 방식이 강한지 보기", "그냥 보유한 것과 비교하기"]),
    ("설정 점검", ["실적 발표일 같은 일정 config.json에 넣기", "빠진 날이 없는지 진행상황에서 보기"]),
    ("네 방식 순위 점검", ["매매 손익과 최대 하락 비교", "계속할지, 끊을지, 분석을 받을지 정하기"]),
]


def label(d):
    d = pd.Timestamp(d)
    return f"{d.month}/{d.day}({DAY[d.weekday()]})"


def is_open(cfg, mkt, d):
    d = pd.Timestamp(d)
    return d.weekday() < 5 and str(d.date()) not in cfg.get("휴장일", {}).get(mkt, [])


def next_open(cfg, mkt, d, n=1):
    d = pd.Timestamp(d)
    while n:
        d += timedelta(days=1)
        n -= is_open(cfg, mkt, d)
    return str(d.date())


def plan_day(cfg, now):
    """오전 9시 전이면 오늘, 아니면 다음 국내 거래일의 계획."""
    today = str(now.date())
    return today if now.hour < 9 and is_open(cfg, "KR", today) else next_open(cfg, "KR", today)


def build(cfg, state, data, now, names, warnings):
    day = plan_day(cfg, now)
    name = lambda s: state["names"].get(s, names.get(s, s))
    money = lambda x, m: ("$" + won(x)) if m == "US" else won(x) + "원"
    hold = cfg["보유기간"]
    orders, manage, expiry = {}, {}, []
    for key, meta in BOOKS.items():
        b = state["books"][key]
        for q in b["pendings"]:
            o = orders.setdefault((q["sym"], q["type"], round(q["entry"], 4)), {
                "sym": name(q["sym"]), "mkt": q["mkt"], "price": money(q["entry"], q["mkt"]),
                "how": "넘으면 매수" if q["type"] == "stop" else "내려오면 매수",
                "stop": money(q["stop"], q["mkt"]), "why": q["why"], "books": []})
            o["books"].append(meta["name"])
        for p in b["positions"]:
            if p["kind"] == "core":
                continue
            run = p["half"] or (p["exit"] != "half" and p["peak"] - p["entry"] >= (p["target"] - p["entry"]) / 2)
            left = max((hold["스윙_절반매도_후_거래일"] if run else hold["스윙_절반매도_전_거래일"]) - p["bars"], 0)
            end = next_open(cfg, p["mkt"], state["last"][p["mkt"]], max(left, 1))
            if p["exit_next"]:
                do = f"시가에 매도 ({p['exit_next']})"
            elif p["half"]:
                do = f"{money(p['stop'], p['mkt'])} 아래로 가거나 추세선이 깨지면 매도"
            else:
                do = f"{money(p['stop'], p['mkt'])}에 손절, {money(p['target'], p['mkt'])}에 {'절반 ' if p['exit'] == 'half' else ''}익절"
            manage.setdefault(key, []).append({"sym": name(p["sym"]), "do": do, "until": label(end)})
            expiry.append((end, f"{name(p['sym'])} 보유 기한 ({meta['name']})"))

    events = [(e["날짜"], f"{'미국' if e['시장'] == 'US' else '국내'}: {e['이름']}") for e in cfg["이벤트"]]
    watch = leaders(data, [c for c in names if c in data], state["last"]["KR"], cfg["종목"]["국내_후보_수"])

    today = []
    if not is_open(cfg, "US", day):
        today.append({"time": "하루", "do": "미국장 휴장"})
    today.append({"time": "하루 종일", "do": f"하루 손실 한도 {cfg['위험관리'].get('하루_최대_손실_비율', 0.03):.0%}: 전부 손절돼도 이 안일 때만 새로 매수"})
    today += [{"time": "09:00~15:30", "do": f"국내 매수 대기 {sum(o['mkt'] == 'KR' for o in orders.values())}건 확인, 보유 종목 손절·익절 관리"}]
    if cfg["단타"]["사용"]:
        today.append({"time": f"{cfg['단타']['진입_시작']}~{cfg['단타']['진입_마감']}",
                      "do": f"거래대금 상위 {cfg['종목']['국내_후보_수']}종목에서 확실한 단타 자리만 찾기. 없는 날이 대부분 (방식마다 최대 {cfg['단타']['하루_최대_횟수']}번)"})
    today.append({"time": "16:47 이후", "do": "국내 결과 기록, 단타 재현, 다음 매수 대기 정하기"})
    if is_open(cfg, "US", day):
        today.append({"time": "밤~새벽", "do": f"미국 매수 대기 {sum(o['mkt'] == 'US' for o in orders.values())}건 확인"})
        today.append({"time": "다음 날 07:23 이후", "do": "미국 결과 기록, 하루 보고 보내기"})
    alerts = [t for d, t in events if d in (day, next_open(cfg, "KR", day))]

    monday = pd.Timestamp(day) - timedelta(days=pd.Timestamp(day).weekday())
    done = set(state["runs"])
    count = len([d for d in done if state["runs"][d].get("KR")])
    week_no = min(max(count - (0 if day in done else -1), 1) - 1, 10**6) // 5
    week = []
    for i in range(5):
        d = str((monday + timedelta(days=i)).date())
        kr, us = is_open(cfg, "KR", d), is_open(cfg, "US", d)
        ran = state["runs"].get(d, {})
        need = [m for m, ok in (("KR", kr), ("US", us)) if ok]
        if not need:
            status = "휴장"
        elif all(ran.get(m) for m in need):
            status = "완료"
        elif d == day:
            status = "다음"
        elif d < (state["started"] or d):
            status = "시작 전"
        elif d < day:
            status = "진행 중" if d >= str((now - timedelta(days=1)).date()) else "빠짐"
        else:
            status = "예정"
        items = [t for x, t in events if x == d] + sorted({t for x, t in expiry if x == d})
        week.append({"date": label(d), "status": status,
                     "market": "국내·미국" if kr and us else "국내만" if kr else "미국만" if us else "둘 다 휴장",
                     "items": items})
    theme, goals = WEEKS[week_no] if week_no < len(WEEKS) else LATER[(week_no - len(WEEKS)) % len(LATER)]

    return {"day": label(day), "date": day, "today": today, "alerts": alerts, "orders": list(orders.values()),
            "manage": [{"book": BOOKS[k]["name"], "rows": v} for k, v in manage.items()],
            "watch": [name(s) for s in watch],
            "todo": ["아침 보고에서 네 방식 순위 확인", "매수 대기 종목 하나 골라 차트와 근거 보기", "어제 손실 거래의 이유 한 줄 적기"],
            "week": {"no": week_no + 1, "theme": theme, "goals": goals, "days": week}}, progress(cfg, state, now, count, warnings)


def progress(cfg, state, now, count, warnings):
    """모의투자가 목표 거래일 중 어디까지 왔는지."""
    start = state["started"]
    missed, d = [], start
    last = max(state["last"].values())
    while d and d <= last:
        for m, txt in (("KR", "국내"), ("US", "미국")):
            if d <= state["last"][m] and is_open(cfg, m, d) and not state["runs"].get(d, {}).get(m):
                missed.append(f"{label(d)} {txt}")
        d = str((pd.Timestamp(d) + timedelta(days=1)).date())
    trades = []
    for key, meta in BOOKS.items():
        t = [x for x in state["books"][key]["trades"] if x["kind"] != "core"]
        trades.append({"key": key, "name": meta["name"], "n": len(t), "swing": sum(x["kind"] == "swing" for x in t),
                       "day": sum(x["kind"] == "day" for x in t), "goal": GOAL_TRADES})
    left = max(GOAL_DAYS - count, 0)
    finish = next_open(cfg, "KR", state["last"]["KR"], left) if left else state["last"]["KR"]
    low = min(x["n"] for x in trades)
    steps = [("첫 기록 남기기", count >= 1, "완료" if count else "첫 실행 대기"),
             ("과거 시험 돌리기", state.get("backtest", False), "완료" if state.get("backtest") else "Actions에서 날짜를 넣고 실행"),
             ("1주차: 5거래일 기록", count >= 5, f"{min(count, 5)}/5일"),
             *[(f"{t}: {n}거래일 기록", count >= n, f"{min(count, n)}/{n}일") for t, n in (("1달", 20), ("3달", 60), ("6달", 123))],
             (f"1년: {GOAL_DAYS}거래일 기록", count >= GOAL_DAYS, f"{min(count, GOAL_DAYS)}/{GOAL_DAYS}일"),
             (f"방식마다 거래 {GOAL_TRADES}회", low >= GOAL_TRADES, f"가장 적은 방식 {low}회"),
             ("1등 선정과 손실 분석", False, "원할 때 Claude 채팅에서 진행")]
    return {"days": count, "goal": GOAL_DAYS, "finish": f"{finish[:4]}년 {label(finish)}" if left else None, "started": label(start),
            "steps": [{"name": a, "done": bool(b), "note": c} for a, b, c in steps], "trades": trades,
            "health": {"KR": label(state["last"]["KR"]), "US": label(state["last"]["US"]), "missed": missed[-10:],
                       "missed_n": len(missed), "warnings": len(warnings)}}


def markdown(p, g):
    bar = "■" * round(g["days"] / g["goal"] * 10) if g["days"] < g["goal"] else "■" * 10
    md = ["### 진행상황", f"{bar.ljust(10, '□')} **{min(g['days'], g['goal'])}/{g['goal']}거래일**"
          + (f" · 예상 종료 {g['finish']}" if g["finish"] else " · 목표를 채웠어요. 계속 돌려도 괜찮아요")]
    md += [f"- [{'x' if s['done'] else ' '}] {s['name']} ({s['note']})" for s in g["steps"]]
    if g["health"]["missed_n"]:
        md.append(f"- 시세가 없어 빠진 날: {', '.join(g['health']['missed'])}")
    md += ["", f"### 일간 계획 · {p['day']}"] + [f"- 주의: {a}" for a in p["alerts"]]
    md += [f"- {t['time']}: {t['do']}" for t in p["today"]]
    md += [f"- 매수 대기 **{o['sym']}** {o['price']} {o['how']}, 손절 {o['stop']} ({', '.join(o['books'])})" for o in p["orders"]]
    for m in p["manage"]:
        md += [f"- 보유 **{r['sym']}** ({m['book']}): {r['do']}, 기한 {r['until']}" for r in m["rows"]]
    w = p["week"]
    md += ["", f"### 주간 계획 · {w['no']}주차 「{w['theme']}」", "", "| 날짜 | 시장 | 상태 | 일정 |", "|---|---|---|---|"]
    md += [f"| {d['date']} | {d['market']} | {d['status']} | {', '.join(d['items']) or '-'} |" for d in w["days"]]
    return md + [""] + [f"- [ ] {x}" for x in w["goals"]]
