"""학습용 기록. 매매 판단에는 전혀 쓰지 않고, 나중에 AI를 학습시킬 재료만 쌓습니다.

data/learn/daily_YYYY-MM.csv   그날 살펴본 모든 종목의 수치 (안 산 종목 포함)
data/learn/signals.csv         매수 대기가 체결됐는지, 안 됐다면 왜인지
data/learn/m5/날짜.csv.gz      국내 5분봉 (무료 데이터는 약 60일만 남아서 미리 저장)

daily의 수치는 모두 그날 종가까지의 정보입니다. 결과(며칠 뒤 수익률)는 일부러 넣지 않습니다.
"""
import csv
import gzip
import io
import numpy as np
from engine import BOOKS, MARKET, event_soon, leaders, setup_for, try_fill

# 매매하지 않고 기록만 하는 미국 대형주. 사람이 고른 고정 명단이라 시가총액 순위와 다를 수 있음
US_WATCH = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "BRK-B", "JPM",
            "LLY", "V", "MA", "XOM", "COST", "WMT", "NFLX", "PG", "JNJ", "HD",
            "ORCL", "BAC", "ABBV", "KO", "PLTR", "AMD", "CSCO", "CRM", "GE", "QQQ"]
DAILY = ["date", "mkt", "sym", "name", "tradable", "candidate", "event", "market_up",
         "open", "high", "low", "close", "volume", "dividend", "split",
         "gap", "ret1", "ret5", "ret20", "ret60", "rsi14", "atr_pct", "vs_ema20", "vs_sma50", "ema20_slope5",
         "vol_ratio20", "value20", "from_high250",
         "hoffman_type", "hoffman_entry", "hoffman_stop", "jeafx_type", "jeafx_entry", "jeafx_stop"]
SIGNALS = ["signal_date", "date", "mkt", "sym", "book", "type", "entry", "stop", "goal", "status", "fill", "why"]


def rsi(c, n=14):
    d = np.diff(c)
    if len(d) < n:
        return None
    up, down = np.maximum(d, 0), np.maximum(-d, 0)
    u, w = up[:n].mean(), down[:n].mean()
    for a, b in zip(up[n:], down[n:]):
        u, w = (u * (n - 1) + a) / n, (w * (n - 1) + b) / n
    return 100.0 if w == 0 and u > 0 else 50.0 if w == 0 else 100 - 100 / (1 + u / w)


def features(b, i):
    """i번째 봉의 종가까지만 보고 계산한 수치."""
    c, v = b.c, b.v
    back = lambda n: c[i] / c[i - n] - 1 if i >= n else None
    row = b.df.iloc[i]
    f = {"open": b.o[i], "high": b.h[i], "low": b.l[i], "close": c[i], "volume": v[i],
         "dividend": float(row.get("Dividends", 0) or 0), "split": float(row.get("Stock Splits", 0) or 0),
         "gap": b.o[i] / c[i - 1] - 1 if i else None,
         "ret1": back(1), "ret5": back(5), "ret20": back(20), "ret60": back(60),
         "rsi14": rsi(c[max(0, i - 250):i + 1]), "atr_pct": b.atr[i] / c[i],
         "vs_ema20": c[i] / b.ema20[i] - 1,
         "vs_sma50": c[i] / b.sma50[i] - 1 if i >= 49 else None,
         "ema20_slope5": b.ema20[i] / b.ema20[i - 5] - 1 if i >= 5 else None,
         "vol_ratio20": v[i] / v[i - 20:i].mean() if i >= 20 and v[i - 20:i].mean() > 0 else None,
         "value20": (c[i - 20:i] * v[i - 20:i]).mean() if i >= 20 else None,
         "from_high250": c[i] / b.h[i - 249:i + 1].max() - 1 if i >= 249 else None}
    for s in ("hoffman", "jeafx"):
        q = setup_for(s, b, i)
        if q:
            f |= {f"{s}_type": q["type"], f"{s}_entry": q["entry"], f"{s}_stop": q["stop"]}
    return f


def tidy(x):
    if isinstance(x, (bool, np.bool_)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return "" if not np.isfinite(x) else f"{x:.8g}" if abs(x) < 1e6 else f"{x:.0f}"
    return "" if x is None else x


def append(path, head, rows, key):
    """이미 있는 줄은 건너뛰고 새 줄만 뒤에 붙입니다."""
    seen = set()
    if path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            seen = {tuple(r[k] for k in key) for r in csv.DictReader(f)}
    rows = [r for r in rows if tuple(str(r[k]) for k in key) not in seen]
    if not rows:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        if new:
            w.writerow(head)
        w.writerows([tidy(r.get(h)) for h in head] for r in rows)
    return len(rows)


class Recorder:
    def __init__(self, cfg):
        self.cfg, self.days, self.signals, self.errors = cfg, [], [], []

    def before(self, book, mkt):
        return [dict(q) for q in book["pendings"] if q["mkt"] == mkt]

    def after(self, book, key, waiting, mkt, date, data):
        """장이 끝난 뒤, 걸어 둔 매수 대기가 어떻게 됐는지."""
        try:
            for q in waiting:
                b = data.get(q["sym"])
                i = b.pos.get(date) if b else None
                hit = next((p for p in book["positions"] + book["trades"][::-1]
                            if p["sym"] == q["sym"] and p["kind"] == "swing" and p.get("date", p.get("in")) == date), None)
                gap = self.cfg["위험관리"]["시가_급등시_매수취소"]
                if hit:
                    status = "체결"
                elif not i:
                    status = "시세 없음"
                elif b.o[i] > b.c[i - 1] * (1 + gap):
                    status = "시가 급등으로 취소"
                elif try_fill(q, b.o[i], b.h[i], b.l[i], b.c[i - 1], gap) is None:
                    status = "가격이 안 닿음"
                else:
                    status = "자리·금액·하루 손실 한도 제한"
                self.signals.append({**{k: q[k] for k in ("mkt", "sym", "type", "entry", "stop", "goal", "why")},
                                     "signal_date": q["date"], "date": date, "book": key, "status": status,
                                     "fill": hit["entry"] if hit else None})
        except Exception as e:
            self.errors.append(f"신호 {type(e).__name__}")

    def daily_rows(self, date, mkt, data, watch, names, pool):
        kr = mkt == "KR"
        trade = [c for c in pool if c in data] if kr else self.cfg["종목"]["미국_추세매매"]
        chosen = set(leaders(data, trade, date, self.cfg["종목"]["국내_후보_수"]) if kr else trade)
        m = data.get(MARKET[mkt])
        mi = m.pos.get(date) if m else None
        up = bool(m.c[mi] > m.ema20[mi]) if mi is not None else None
        ev = event_soon(self.cfg, mkt, date) or ""
        every = {**{s: data[s] for s in ([*names, MARKET["KR"]] if kr else
                 [*trade, *self.cfg["종목"]["미국_장기보유"]]) if s in data}, **({} if kr else watch)}
        for s, b in every.items():
            i = b.pos.get(date)
            if i is not None:
                yield {"date": date, "mkt": mkt, "sym": s, "name": names.get(s, s), "tradable": s in trade,
                       "candidate": s in chosen, "event": ev, "market_up": up, **features(b, i)}

    def save(self, folder, data, watch, names, pool, m5, until):
        """실패해도 모의투자는 그대로 진행되도록 오류를 모아 두기만 합니다."""
        for label, job in (("종목 수치", lambda: self._daily(folder, data, watch, names, pool)),
                           ("신호", lambda: append(folder / "signals.csv", SIGNALS, self.signals,
                                                 ("date", "book", "sym"))),
                           ("5분봉", lambda: save_m5(folder / "m5", m5 or {}, until))):
            try:
                job()
            except Exception as e:
                self.errors.append(f"{label} {type(e).__name__}")
        return self.errors

    def _daily(self, folder, data, watch, names, pool):
        months = {}
        for date, mkt in self.days:
            months.setdefault(date[:7], []).extend(self.daily_rows(date, mkt, data, watch, names, pool))
        for month, rows in months.items():
            append(folder / f"daily_{month}.csv", DAILY, rows, ("date", "sym"))


def save_m5(folder, m5, until):
    """장이 끝난 날의 5분봉만 날짜별로 저장. 빠졌던 종목은 나중에 채웁니다."""
    days = {}
    for s, (b, _) in m5.items():
        for i, t in enumerate(b.idx):
            d = t.strftime("%Y-%m-%d")
            if d <= until:
                days.setdefault(d, {}).setdefault(s, []).append(
                    [s, t.strftime("%H:%M")] + [tidy(float(x[i])) for x in (b.o, b.h, b.l, b.c, b.v)])
    for d, syms in days.items():
        path = folder / f"{d}.csv.gz"
        old = []
        if path.exists():
            with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
                old = list(csv.reader(f))[1:]
        have = {r[0] for r in old}
        new = [r for s, rows in syms.items() if s not in have and len(rows) > 20 for r in rows]
        if not new:
            continue
        text = io.StringIO()
        csv.writer(text, lineterminator="\n").writerows(
            [["sym", "time", "open", "high", "low", "close", "volume"], *old, *new])
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(text.getvalue().encode(), mtime=0))
