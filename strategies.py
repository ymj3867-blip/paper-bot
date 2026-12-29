"""매수 자리를 찾는 규칙 모음. 모두 '그 시점까지의 봉'만 봅니다."""
import numpy as np
import pandas as pd


def won(x):
    return f"{x:,.0f}" if x >= 1000 else f"{x:,.2f}"


def when(t):
    return t if isinstance(t, str) else t.strftime("%m-%d %H:%M")


class Bars:
    """봉 데이터와 지표를 미리 계산해 둔 상자."""

    def __init__(self, df):
        self.df = df
        self.idx = df.index
        self.o, self.h, self.l, self.c, self.v = (
            df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close", "Volume"))
        c = df["Close"]
        prev = c.shift()
        tr = pd.concat([df["High"] - df["Low"], (df["High"] - prev).abs(),
                        (df["Low"] - prev).abs()], axis=1).max(axis=1)
        self.ema20 = c.ewm(span=20, adjust=False).mean().to_numpy()
        self.sma50 = c.rolling(50).mean().to_numpy()
        self.mid = c.ewm(span=35, adjust=False).mean().to_numpy()
        self.atr = tr.ewm(alpha=1 / 35, adjust=False).mean().to_numpy()
        d = c.diff()
        up = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
        down = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
        self.rsi = (100 * up / (up + down).replace(0, np.nan)).fillna(50).to_numpy()
        self.pos = {t: i for i, t in enumerate(df.index)}
        h, n = self.h, len(df)
        # 캔들 3개 규칙: 가운데가 가장 높으면 스윙 고점
        self.swing_high = np.zeros(n, bool)
        if n > 2:
            self.swing_high[1:-1] = (h[1:-1] > h[:-2]) & (h[1:-1] > h[2:])


def rsi_note(b, i, side=10, keep=30):
    """기록용. 매수 판단에는 쓰지 않습니다. 살 때 RSI와, 그전에 확정된 고점들의 RSI(나중에 RSI 커널 분석에 사용)."""
    tops = []
    for k in range(i - side, side - 1, -1):
        if b.h[k] == b.h[k - side:k + side + 1].max():
            tops.append(round(float(b.rsi[k]), 1))
            if len(tops) == keep:
                break
    return {"rsi": round(float(b.rsi[i]), 1), "rsi_tops": tops}


def uptrend(b, i):
    """호프먼 추세 필터: 20일선 상승 + 정배열 + 횡보 구간 밖."""
    if i < 55:
        return False
    return (b.ema20[i] > b.ema20[i - 5] and b.c[i] > b.ema20[i] > b.sma50[i]
            and b.c[i] > b.mid[i] + 0.5 * b.atr[i])


def hoffman_setup(b, i, wait=20):
    """IRB 봉(시가·종가가 고가보다 45% 이상 아래, 지표의 빨간 화살표)을 찾습니다. 매수는 그 봉의 고가 돌파 시."""
    if i < 55 or not (b.c[i] > b.ema20[i] > b.sma50[i]):
        return None
    for k in range(i, max(55, i - wait), -1):
        rng = b.h[k] - b.l[k]
        if rng <= 0 or rng > 2 * b.atr[k]:
            continue
        top_body = max(b.o[k], b.c[k])
        if top_body > b.h[k] - 0.45 * rng or not uptrend(b, k):
            continue
        if k < i and (b.h[k + 1:i + 1].max() > b.h[k] or b.c[k + 1:i + 1].min() < b.l[k]):
            continue  # 이미 돌파했거나 무너진 자리
        why = (f"상승 추세(20선 상승, 주가 > 20선 > 50선)에서 {when(b.idx[k])} 봉이 고가 대비 "
               f"{(b.h[k] - top_body) / rng:.0%} 밀린 눌림 봉(IRB). 그 봉의 고가 {won(b.h[k])} 돌파에 매수")
        return {"type": "stop", "entry": b.h[k], "stop": b.l[k], "goal": None, "made": k, "why": why}
    return None


def _last_swing_high(b, before, look=30):
    for s in range(before - 1, max(0, before - look), -1):
        if b.swing_high[s]:
            return b.h[s]
    return None


def _is_order_block(b, k):
    """음봉 k를 다음 양봉이 완전히 감싸면(장악형) k가 오더블록."""
    return b.c[k] < b.o[k] and b.c[k + 1] > b.o[k] and b.o[k + 1] <= b.c[k] * 1.002


def jeafx_zone(b, i, max_age=60, room_r=3.0):
    """안 채운 오더블록을 찾습니다. 매수는 가격이 되돌아와 닿을 때."""
    for k in range(i - 2, max(2, i - max_age), -1):
        if not _is_order_block(b, k):
            continue
        top, bottom = b.h[k], b.l[k]
        if not b.l[k + 2] > top:                      # 뻥 뚫린 빈칸(임밸런스)
            continue
        if b.l[k + 2:i + 1].min() <= top:             # 이미 채운 구간은 버림
            continue
        sh = _last_swing_high(b, k)
        if sh is None or b.c[k + 1:min(k + 11, i + 1)].max() <= sh:  # 몸통 돌파(BOS)
            continue
        stop = bottom * 0.999
        goal = b.h[k:i + 1].max()
        if goal - top < room_r * (top - stop):        # 손익비 1:3 여유
            continue
        why = (f"{when(b.idx[k])} 음봉을 다음 양봉이 감싼 오더블록({won(bottom)}~{won(top)}). "
               f"직전 고점 {won(sh)}을 몸통으로 돌파했고 빈칸을 아직 안 채움. 되돌아와 {won(top)}에 닿으면 매수")
        return {"type": "limit", "entry": top, "stop": stop, "goal": goal, "made": k, "why": why}
    return None


def jeafx_intraday(b5, i, start, zone):
    """큰 구간(1시간봉)에 닿은 뒤 5분봉에서 구조가 꺾이면, 겹치는 구간에서 매수."""
    lo, hi = zone["stop"], zone["entry"]
    touched = np.nonzero(b5.l[start:i + 1] <= hi)[0]
    if not len(touched):
        return None
    t0 = start + touched[0]
    if b5.c[t0:i + 1].min() < lo:
        return None
    for k in range(i - 1, t0 - 1, -1):
        if not _is_order_block(b5, k) or b5.l[k] > hi or b5.h[k] < lo:
            continue
        sh = _last_swing_high(b5, k)
        if sh is None:
            continue
        broke = np.nonzero(b5.c[k + 1:i + 1] > sh)[0]
        if not len(broke):
            continue
        entry = min(b5.h[k], hi)
        after = k + 1 + broke[0]
        if after < i and b5.l[after + 1:i + 1].min() <= entry:
            continue
        if entry <= lo:
            continue
        why = (f"1시간봉 오더블록({won(lo)}~{won(hi)})에 닿은 뒤, 5분봉에서 {when(b5.idx[after])}에 직전 고점 "
               f"{won(sh)}을 몸통으로 돌파. 두 오더블록이 겹치는 {won(entry)}에서 매수")
        return {"type": "limit", "entry": entry, "stop": lo, "goal": zone["goal"], "made": k, "why": why}
    return None


def trendline_broken(b, i, side=5):
    """앞뒤 5거래일보다 낮은 저점 두 개를 이은 상승 추세선을 종가가 깼는가."""
    lows = []
    for k in range(i - side, max(side, i - 120), -1):
        if b.l[k] == b.l[k - side:k + side + 1].min():
            lows.append(k)
            if len(lows) == 2:
                break
    if len(lows) < 2:
        return False
    p2, p1 = lows
    if b.l[p2] <= b.l[p1]:
        return False
    line = b.l[p2] + (b.l[p2] - b.l[p1]) / (p2 - p1) * (i - p2)
    return b.c[i] < line
