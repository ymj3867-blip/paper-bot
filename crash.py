"""폭락 대비. 폭락을 미리 맞히지 않고, 급락이 확인되면 새로 사는 금액을 절반으로 줄입니다.

경보 켜짐: 지수 ETF가 하루 4% 이상 또는 5거래일에 7% 이상 하락
경보 꺼짐: 그 뒤 종가가 20일선 위로 올라옴
국내는 한국 지수와 전날 밤 미국 지수를 함께 보고, 미국은 미국 지수만 봅니다. 항상 전날까지의 종가만 씁니다.

왜 전부 팔지 않나: 1997년 6월부터 2026년 12월까지 코스피와 S&P500으로 시험해 보니, 경보 때마다 빠져나오면
수익이 줄고 최대 하락도 나아지지 않았습니다. 경보 뒤 5거래일 평균 수익은 평소보다 낮지 않았습니다.
반면 하루 출렁임은 평소의 2~3배였습니다. 그래서 팔지 않고, 새로 사는 크기만 줄입니다.
"""
import pandas as pd

ONE_DAY, FIVE_DAYS, LINE, SIZE = 0.04, 0.07, 20, 0.5
INDEX, WATCH, NAME = {"KR": "069500", "US": "VOO"}, {"KR": ("KR", "US"), "US": ("US",)}, {"KR": "한국", "US": "미국"}

# 사건 직전 종가에서 130거래일 안의 최저 종가까지. (하락률 %, 저점까지 거래일, 직전 가격 회복까지 거래일)
EVENTS = [
    {"name": "9·11 테러", "date": "2001-09", "KR": (-14.9, 5, 37), "US": (-11.6, 5, 19)},
    {"name": "리먼 파산", "date": "2008-09", "KR": (-36.5, 28, 212), "US": (-46.0, 121, 573)},
    {"name": "코로나", "date": "2020-02", "KR": (-34.1, 21, 105), "US": (-33.9, 23, 126)},
    {"name": "러시아·우크라이나 전쟁", "date": "2022-02", "KR": (-15.7, 89, 510), "US": (-13.2, 79, 118)},
    {"name": "트럼프 관세 전쟁", "date": "2025-04", "KR": (-8.5, 5, 15), "US": (-12.1, 4, 21)},
    {"name": "미국·이란 전쟁", "date": "2026-02", "KR": (-19.1, 21, 36), "US": (-7.8, 21, 30)},
]


def alarms(close):
    """날마다 그날 종가까지만 보고 경보가 켜져 있는지."""
    c = list(map(float, close))
    line = pd.Series(c, dtype=float).ewm(span=LINE, adjust=False).mean().tolist()
    on, out = False, []
    for i in range(len(c)):
        if i >= LINE:
            hit = c[i] / c[i - 1] - 1 <= -ONE_DAY or c[i] / c[i - 5] - 1 <= -FIVE_DAYS
            on = hit or (on and c[i] <= line[i])
        out.append(on)
    return out


def marks(b):
    if not hasattr(b, "alarm_days"):
        b.alarm_days = alarms(b.c)
    return b.alarm_days


def scale(data, mkt, date):
    """date에 새로 살 때 평소 금액의 몇 배를 살지. 그 전날까지의 종가로 정합니다."""
    for m in WATCH[mkt]:
        b = data.get(INDEX[m])
        if b is None:
            continue
        i = int(b.idx.searchsorted(date)) - 1
        if i >= 0 and marks(b)[i]:
            return SIZE
    return 1.0


def view(data):
    now = []
    for m, sym in INDEX.items():
        b = data.get(sym)
        if b is None or len(b.c) < LINE + 1:
            continue
        on, i = marks(b), len(b.c) - 1
        since = i
        while on[i] and since and on[since - 1]:
            since -= 1
        peak = b.c.max()
        now.append({"mkt": m, "name": NAME[m], "on": on[i], "date": b.idx[i], "since": b.idx[since] if on[i] else None,
                    "one": round((b.c[i] / b.c[i - 1] - 1) * 100, 2), "five": round((b.c[i] / b.c[i - 5] - 1) * 100, 2),
                    "drop": round((b.c[i] / peak - 1) * 100, 1)})
    half = {m: any(x["on"] for x in now if x["mkt"] in WATCH[m]) for m in WATCH}
    return {"now": now, "half": half, "events": EVENTS}


def markdown(v):
    md = ["### 폭락 대비", ""]
    for x in v["now"]:
        state = f"**경보** ({x['since']}부터)" if x["on"] else "평소"
        md.append(f"- {x['name']}: {state} · 하루 {x['one']:+.2f}%, 5거래일 {x['five']:+.2f}%, 최근 고점 대비 {x['drop']:.1f}%")
    who = [NAME[m] for m, h in v["half"].items() if h]
    return md + [f"- 새로 사는 금액: {'·'.join(who) + ' 주식은 평소의 절반' if who else '평소대로'}"]
