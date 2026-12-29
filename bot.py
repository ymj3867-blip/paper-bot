"""모의투자 봇 실행 파일.

python bot.py                         오늘까지 밀린 거래일을 처리하고 대시보드 갱신
python bot.py --backtest 2021-01-01   과거 데이터로 같은 규칙을 시험
"""
import argparse
import copy
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd
import ai_book
import bear
import compare
import crash
import daily
import learn
import limits
import longhold
import mix
import trend
import vwap
import wall
import whatif
import ready
import record
from engine import BOOKS, Costs, new_book, process_day, stats
from plan import build, markdown
from strategies import Bars, won

ROOT = Path(__file__).parent
STATE, VIEW, BT = ROOT / "data/state.json", ROOT / "docs/data.json", ROOT / "docs/backtest.json"
REPORT = ROOT / "report.md"
KST, NY = ZoneInfo("Asia/Seoul"), ZoneInfo("America/New_York")
BENCH_KR, BENCH_US = "069500", "VOO"
# 시가총액 목록을 못 받아올 때만 쓰는 예비 명단 (순위는 바뀔 수 있음)
FALLBACK = {"005930": "삼성전자", "000660": "SK하이닉스", "402340": "SK스퀘어", "373220": "LG에너지솔루션",
    "207940": "삼성바이오로직스", "009150": "삼성전기", "005380": "현대차", "032830": "삼성생명", "068270": "셀트리온",
    "000270": "기아", "105560": "KB금융", "055550": "신한지주", "012450": "한화에어로스페이스", "329180": "HD현대중공업",
    "034020": "두산에너빌리티", "028260": "삼성물산", "035420": "NAVER", "006400": "삼성SDI", "012330": "현대모비스",
    "086790": "하나금융지주", "005490": "POSCO홀딩스", "042660": "한화오션", "015760": "한국전력", "051910": "LG화학",
    "010130": "고려아연", "035720": "카카오", "316140": "우리금융지주", "034730": "SK", "009540": "HD한국조선해양"}


def kr_universe(n, warn):
    """코스피 시가총액 상위 n개. 우선주는 본주와 겹쳐서 제외."""
    try:
        import FinanceDataReader as fdr
        t = fdr.StockListing("KOSPI")
        t = t[t["Code"].astype(str).str.match(r"^\d{5}0$")].sort_values("Marcap", ascending=False).head(n)
        if len(t) == n:
            return dict(zip(t["Code"], t["Name"]))
        raise ValueError(f"{len(t)}개만 받음")
    except Exception as e:
        warn.append(f"시가총액 순위를 못 받아 예비 명단을 썼어요 ({type(e).__name__})")
        return dict(list(FALLBACK.items())[:n])


def history(ticker, warn=None, **kw):
    import yfinance as yf
    for attempt in range(3):
        try:
            df = yf.Ticker(ticker).history(auto_adjust=False, actions=True, **kw)
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            df = df[(df["Volume"] > 0) | ticker.endswith("=X")]
            if len(df):
                return df
        except Exception as e:
            err = type(e).__name__
        else:
            err = "빈 데이터"
    if warn is not None:
        warn.append(f"{ticker} 시세를 못 받았어요 ({err})")
    return None


def load_daily(tickers, start, warn):
    out = {}
    for name, yahoo in tickers.items():
        df = history(yahoo, warn, start=start, interval="1d")
        if df is not None:
            df.index = df.index.strftime("%Y-%m-%d")
            out[name] = Bars(df[~df.index.duplicated(keep="last")])
    return out


def load_m5(codes, warn):
    out = {}
    for c in codes:
        df = history(c + ".KS", None, start=str((datetime.now(KST) - timedelta(days=55)).date()), interval="5m")
        if df is None:
            continue
        df = df.tz_convert(KST)
        h = df.resample("1h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last",
                                   "Volume": "sum"}).dropna()
        out[c] = (Bars(df), Bars(h))
    if len(out) < len(codes) / 2:
        warn.append(f"5분봉을 {len(out)}/{len(codes)}종목만 받아 단타 재현을 건너뛰었어요")
        return {}
    return out


def closed_until(now):
    """장이 끝나 봉이 확정된 마지막 날짜 (시장별)."""
    k, n = now.astimezone(KST), now.astimezone(NY)
    kr = k.date() if (k.hour, k.minute) >= (16, 0) else k.date() - timedelta(days=1)
    us = n.date() if (n.hour, n.minute) >= (16, 30) else n.date() - timedelta(days=1)
    return {"KR": str(kr), "US": str(us)}


def trading_days(data, syms, after, until):
    """절반 넘는 종목에 시세가 있는 날만 거래일로 인정."""
    n = {}
    for s in syms:
        for d in (data[s].idx if s in data else ()):
            if after < d <= until:
                n[d] = n.get(d, 0) + 1
    return sorted(d for d, k in n.items() if k * 2 > len(syms))


def fx_on(fx, date):
    i = fx.idx.searchsorted(date, side="right") - 1
    return float(fx.c[max(i, 0)])


def benchmark(data, fx, dates, start_money, cfg):
    """비교 기준: 코스피200 ETF와 VOO를 반반 사서 그냥 들고 있기 (배당 포함)."""
    kr, us = data.get(BENCH_KR), data.get(BENCH_US)
    if not (kr and us and dates):
        return []
    out, first = [], None
    for d in dates:
        v = []
        for b, tax in ((kr, cfg["비용"]["국내_배당세"]), (us, cfg["비용"]["미국_배당세"])):
            i = b.idx.searchsorted(d, side="right") - 1
            if i < 0:
                return []
            i0 = max(b.idx.searchsorted(dates[0], side="right") - 1, 0)
            div = b.df["Dividends"].to_numpy(float)[i0 + 1:i + 1].sum() if "Dividends" in b.df else 0
            v.append((b.c[i] + div * (1 - tax)) * (fx_on(fx, d) if b is us else 1))
        first = first or v
        out.append([d, round(start_money / 2 * (v[0] / first[0] + v[1] / first[1]))])
    return out


def run(cfg, state, data, fx, names, until, m5=None, live=True, pool=None, rec=None):
    kr = [c for c in (pool or names) if c in data]  # 새로 살 수 있는 후보
    m5 = {c: x for c, x in (m5 or {}).items() if c in kr}
    us = cfg["종목"]["미국_추세매매"]
    twin_cfg, twin = limits.start(cfg, state)
    days = [(d, "KR") for d in trading_days(data, list(names), state["last"]["KR"], until["KR"])]
    days += [(d, "US") for d in trading_days(data, us, state["last"]["US"], until["US"])]
    for date, mkt in sorted(days):
        rate = fx_on(fx, date) if mkt == "US" else 1.0
        for key, meta in BOOKS.items():
            waiting = rec.before(state["books"][key], mkt) if rec else None
            process_day(state["books"][key], meta, cfg, mkt, date, data, rate, kr, m5, live)
            if rec:
                rec.after(state["books"][key], key, waiting, mkt, date, data)
            if twin:
                process_day(twin[key], meta, twin_cfg, mkt, date, data, rate, kr, m5, live)
                twin[key]["feed"] = []
        if rec:
            rec.days.append((date, mkt))
        if mkt == "KR" and "long" in state:
            longhold.process(state["long"], cfg, date, data, kr)
        state["last"][mkt] = date
        state["runs"].setdefault(date, {})[mkt] = True
    return len(days)


def view(cfg, state, data, fx, names, warn, note=""):
    start = sum(cfg["계좌"].values())
    books = {}
    for key, meta in BOOKS.items():
        b = state["books"][key]
        books[key] = {"name": meta["name"], "stats": stats(b, start), "equity": b["equity"],
            "positions": [{"sym": p["sym"], "kind": p["kind"], "date": p["date"], "entry": p["entry"],
                           "last": p["last"], "stop": p["stop"], "target": p["target"], "stop0": p["stop0"],
                           "why": p["why"], "log": p["log"], "exit": p["exit"], "rsi": p.get("rsi"), "half": p["half"],
                           "value": round(p["qty"] * p["last"] * p["fx"]), "mkt": p["mkt"],
                           "pnl": round(p["back"] + p["qty"] * p["last"] * p["fx"] - p["cost"])}
                          for p in b["positions"]],
            "pendings": b["pendings"], "trades": b["trades"][::-1][:200]}
    dates = sorted({d for b in state["books"].values() for d, _ in b["equity"]})
    return {"updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"), "start": start, "note": note,
            "started": state.get("started"), "days": len({d for d in dates if d >= (state.get("started") or "")}),
            "names": {**state.get("names", {}), **names}, "warnings": warn, "books": books, "limits": limits.compare(cfg, state, start),
            "crash": crash.view(data), "bear": bear.view(cfg, data),
            "bench": benchmark(data, fx, dates, start, cfg)}


def what_if(v, data, cfg):
    rows = [(b["name"], b["stats"]["equity"], [(p["sym"], p["value"]) for p in b["positions"]]) for b in v["books"].values()]
    if v.get("wall"):
        rows.append(("월가 5인 위원회", v["wall"]["now"], [("", v["wall"]["stock"])]))
    if v.get("trend"):
        rows.append(("지수 추세 계좌", v["trend"]["now"], [("", v["trend"]["stock"])]))
    if v.get("mix"):
        rows.append(("80:20 계좌", v["mix"]["now"], [("", v["mix"]["stock"])]))
    if v.get("vwap"):
        rows.append(("영상 방법 (고친 방식)", v["vwap"]["now"], [("", v["vwap"]["stock"])]))
    v["worst"] = whatif.worst_day(rows)
    v["replay"] = {}
    for key, b in v["books"].items():
        for p in b["pendings"]:
            if p["sym"] in data:
                goal = p.get("goal") or Costs(cfg, p["mkt"]).reward(p["entry"], p["stop"], 3)
                odds = whatif.replay(data[p["sym"]], p["entry"], p["stop"], goal)
                if odds:
                    v["replay"][f"{key}:{p['sym']}"] = odds


def save_charts(state, data, m5):
    """거래한 종목의 봉을 저장해서 대시보드가 차트를 그리게 합니다."""
    out = ROOT / "docs/bars"
    out.mkdir(parents=True, exist_ok=True)
    pack = lambda b, a, z, name: [[name(b.idx[i])] + [round(float(x[i]), 2) for x in (b.o, b.h, b.l, b.c)]
                                  for i in range(max(a, 0), z)]
    daily, intra = set(), set()
    for b in state["books"].values():
        daily |= {x["sym"] for x in b["positions"] + b["pendings"]}
        for t in b["trades"]:
            if t["kind"] == "day":
                intra.add((t["sym"], t["in"][:10]))
            else:
                daily.add(t["sym"])
    for s in daily:
        if s in data:
            n = len(data[s].idx)
            (out / f"{s}.json").write_text(json.dumps(pack(data[s], n - 130, n, str)))
    for s, d in intra:
        path = out / f"{s}_{d}.json"
        if not path.exists() and m5 and s in m5:
            b = m5[s][0]
            idx = [i for i, t in enumerate(b.idx) if t.strftime("%Y-%m-%d") == d]
            if idx:
                path.write_text(json.dumps(pack(b, idx[0], idx[-1] + 1, lambda t: t.strftime("%Y-%m-%d %H:%M"))))


def report(v, state):
    """매일 받아 볼 포트폴리오 요약 (GitHub 이슈 댓글로 전송)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    name = lambda s: v["names"].get(s, s)
    pct = lambda x: "-" if x is None else f"{x:+.2f}%"
    md = [f"## {v['updated'][:10]} 모의투자 포트폴리오 ({v['days']}거래일째)", "", *compare.markdown(v.get("compare")), "", "### 하락장 현금 지키기", "", *(f"- {x['text']}" for x in v["bear"]), "",
          *markdown(v["plan"], v["progress"]), "", *crash.markdown(v["crash"]), "", *ready.markdown(v["ready"]), "", *v.get("learn", []), "", *(ai_book.markdown(v["ai"]) if v.get("ai") else []), "", *limits.markdown(v["limits"]), "", "### 네 방식 순위", "",
          "| 방식 | 매매 손익 | 평가 금액 | 수익률 | 최대 하락 | 끝난 거래 | 승률 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for b in sorted(v["books"].values(), key=lambda b: -b["stats"]["active"]):
        s = b["stats"]
        md.append(f"| {b['name']} | {s['active']:+,}원 | {s['equity']:,}원 | {pct(s['ret'])} | {s['mdd']:.2f}% | {s['trades']}회 | "
                  f"{'-' if s['win'] is None else str(s['win']) + '%'} |")
    if v["bench"]:
        last = v["bench"][-1][1]
        md.append(f"| 그냥 보유했다면 | | {last:,}원 | {pct((last / v['start'] - 1) * 100)} | | | |")
    for key, b in v["books"].items():
        md += ["", f"### {b['name']}"]
        feed = state["books"][key]["feed"]
        for e in feed:
            md.append(f"- **{e['act']}** {name(e['sym'])} · {e['t']} · {'$' if e['mkt'] == 'US' else ''}{won(e['price'])}"
                      f"{'' if e['pct'] is None else f' · {pct(e["pct"])}'}  \n  근거: {e['why']}")
        if not feed:
            md.append("- 새 거래 없음")
        for p in b["positions"]:
            gain = (p["last"] / p["entry"] - 1) * 100
            md.append(f"- 보유 중 {name(p['sym'])}{' (장기)' if p['kind'] == 'core' else ''}: {pct(gain)}, {p['pnl']:+,}원")
    md += longhold.markdown(v["long"])
    if v.get("mix"):
        md += ["", *mix.markdown(v["mix"])]
    if v.get("trend"):
        md += ["", *trend.markdown(v["trend"])]
    if v.get("vwap"):
        md += ["", *vwap.markdown(v["vwap"])]
    if v.get("wall"):
        md += ["", *wall.markdown(v["wall"])]
    if repo:
        owner, r = repo.split("/")
        md += ["", f"[차트와 전체 기록 보기](https://{owner.lower()}.github.io/{r}/)"]
    md += [""] + [f"> 주의: {w}" for w in v["warnings"]]
    png = f"docs/daily/{v['updated'][:10]}.png"
    drawn = daily.picture(v["books"], v["start"], ROOT / png)
    link = f"https://raw.githubusercontent.com/{repo}/{os.environ.get('GITHUB_REF_NAME', 'main')}/{png}"
    md += daily.markdown(v["books"], v["start"], link if drawn and repo else None)
    return "\n".join(md)


def write(path, obj):
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest", metavar="시작일")
    args = ap.parse_args()
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    warn, now = [], datetime.now(ZoneInfo("UTC"))
    until = closed_until(now)
    names = kr_universe(cfg["종목"]["국내_시총_상위"], warn)
    pool = list(names)
    if args.backtest:
        begin = str(pd.Timestamp(args.backtest).date())
        state = None
    else:
        begin = str((now - timedelta(days=500)).date())
        state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else None
        if state:  # 순위에서 빠졌어도 아직 들고 있는 종목은 계속 관리
            for b in [*state["books"].values(), *state.get("twin", {}).get("books", {}).values()]:
                for p in b["positions"]:
                    if p["mkt"] == "KR" and p["sym"] not in names:
                        names[p["sym"]] = state["names"].get(p["sym"], p["sym"])
            for p in state.get("long", {}).get("stocks", []):
                if p["sym"] not in names:
                    names[p["sym"]] = state["names"].get(p["sym"], p["sym"])
            for p in state.get("vwap", {}).get("positions", []) + state.get("mix", {}).get("book", {}).get("positions", []):
                if p["mkt"] == "KR":
                    names.setdefault(p["sym"], state["names"].get(p["sym"], p["sym"]))
        try:  # 위원회 계좌가 들고 있는 종목도 시세를 계속 받음
            for p in json.loads((STATE.parent / "wall.json").read_text(encoding="utf-8"))["positions"]:
                if p["mkt"] == "KR":
                    names.setdefault(p["sym"], state["names"].get(p["sym"], p["sym"]))
        except (OSError, ValueError, KeyError):
            pass
        try:  # AI 가상 계좌가 들고 있는 종목도 시세를 계속 기록
            held = json.loads((STATE.parent / "ai.json").read_text(encoding="utf-8"))["markets"]["KR"]
            for p in held["positions"] + held["pendings"]:
                names.setdefault(p["sym"], p["name"])
        except (OSError, ValueError, KeyError):
            pass
    us = cfg["종목"]["미국_추세매매"] + cfg["종목"]["미국_장기보유"]
    tickers = {**{c: c + ".KS" for c in names}, **{s: s for s in us}, BENCH_KR: BENCH_KR + ".KS",
               BENCH_US: BENCH_US}
    data_from = str((pd.Timestamp(begin) - timedelta(days=320 if args.backtest else 0)).date())
    data = load_daily(tickers, data_from, warn)
    fx = load_daily({"FX": "KRW=X"}, data_from, warn).get("FX")
    if fx is None or sum(c in data for c in names) < len(names) / 2 or any(s not in data for s in us):
        print("\n".join(warn))
        sys.exit("필수 시세를 받지 못해 아무것도 바꾸지 않고 멈췄어요. 다음 실행 때 이어서 처리합니다.")

    if state is None:
        last = {}
        for m, syms in (("KR", list(names)), ("US", cfg["종목"]["미국_추세매매"])):
            d = trading_days(data, syms, "0", until[m])
            last[m] = max([x for x in d if x < begin], default="0") if args.backtest else d[-2]
        state = {"last": last, "books": {k: new_book(cfg) for k in BOOKS}, "names": {},
                 "started": None if args.backtest else until["KR"], "runs": {}}
    state["names"].update(names)
    state.setdefault("runs", {d: {"KR": True, "US": True} for d, _ in state["books"]["hoffman"]["equity"]})

    if args.backtest:
        cfg["단타"]["사용"] = False
        run(cfg, state, data, fx, names, until, live=False)
        note = (f"{begin}부터 과거 시험. 지금 시가총액 상위인 종목으로 과거를 돌린 거라 "
                "실제보다 좋게 나올 수 있고, 단타는 빠져 있어요.")
        write(BT, view(cfg, state, data, fx, names, warn, note))
        print("백테스트 완료")
        return
    state.setdefault("long", longhold.new())
    m5 = load_m5(list(names), warn) if cfg["단타"]["사용"] else None
    rec = record.Recorder(cfg)
    n = run(cfg, state, data, fx, names, until, m5, pool=pool, rec=rec)
    # 여기서부터는 학습용 기록. 매매가 다 끝난 뒤라 결과에 영향을 주지 않음
    watch = (load_daily({s: s for s in record.US_WATCH}, data_from, [])
             if any(m == "US" for _, m in rec.days) else {})
    if rec.save(STATE.parent / "learn", data, watch, {**state["names"], **names}, pool, m5, until["KR"]):
        warn.append(f"학습용 기록 일부를 저장하지 못했어요 ({', '.join(rec.errors)})")
    v = view(cfg, state, data, fx, names, warn)
    v["long"] = longhold.view(state["long"], v["names"], cfg)
    state["backtest"] = BT.exists()
    v["plan"], v["progress"] = build(cfg, state, data, datetime.now(KST), {c: names[c] for c in pool}, warn)
    v["days"] = v["progress"]["days"]
    hold = round((v["bench"][-1][1] / v["start"] - 1) * 100, 2) if v["bench"] else None
    v["ready"] = ready.check(state["books"], {k: b["stats"] for k, b in v["books"].items()}, v["days"], hold)
    try:
        v["ai"] = ai_book.step(STATE.parent / "learn", STATE.parent / "ai.json", cfg)
    except Exception as e:  # AI 계좌가 실패해도 네 방식은 계속. 다음 실행 때 이어서 처리
        warn.append(f"AI 가상 계좌를 이번에는 처리하지 못했어요 ({type(e).__name__})")
    extra = cfg.get("추가_계좌", [])
    if "월가" in extra:
        try:
            members = {"KR": pool, "US": [s for s in record.US_WATCH if s != "QQQ"]}
            acc = wall.step(STATE.parent / "wall.json", cfg, data, lambda d: fx_on(fx, d), members, state["last"],
                            lambda: watch or load_daily({s: s for s in members["US"]}, data_from, []))
            v["wall"] = wall.view(acc, {**state["names"], **names}, cfg)
            write(STATE.parent / "wall.json", acc)
        except Exception as e:  # 위원회 계좌가 실패해도 네 방식은 계속. 다음 실행 때 이어서 처리
            warn.append(f"월가 위원회 계좌를 이번에는 처리하지 못했어요 ({type(e).__name__})")
    if "80:20" in extra:
        try:
            state["mix"] = mix.step(copy.deepcopy(state.get("mix") or mix.new(cfg)), cfg, data, lambda d: fx_on(fx, d), state["last"], [c for c in pool if c in data])
            v["mix"] = mix.view(state["mix"], {**state["names"], **names})
        except Exception as e:
            warn.append(f"80:20 계좌를 이번에는 처리하지 못했어요 ({type(e).__name__})")
    if "지수 추세" in extra:
        try:
            state["trend"] = trend.step(copy.deepcopy(state.get("trend") or trend.new()), cfg, data, lambda d: fx_on(fx, d), state["last"])
            v["trend"] = trend.view(state["trend"])
        except Exception as e:
            warn.append(f"지수 추세 계좌를 이번에는 처리하지 못했어요 ({type(e).__name__})")
    if "영상" in extra:
        try:
            members = {"KR": pool, "US": [s for s in record.US_WATCH if s != "QQQ"]}
            state["vwap"] = vwap.step(copy.deepcopy(state.get("vwap") or vwap.new()), cfg, data, members, lambda d: fx_on(fx, d), state["last"],
                                      lambda: watch or load_daily({s: s for s in members["US"]}, data_from, []),
                                      lambda: {s: history(s, None, period="7d", interval="1m") for s in vwap.FAST_SYMS})
            v["vwap"] = vwap.view(state["vwap"], {**state["names"], **names}, cfg)
        except Exception as e:
            warn.append(f"영상 방법 계좌를 이번에는 처리하지 못했어요 ({type(e).__name__})")
    try:
        what_if(v, data, cfg)
    except Exception as e:
        warn.append(f"미리 해 보는 계산을 이번에는 건너뛰었어요 ({type(e).__name__})")
    try:
        v["compare"] = compare.build(cfg, state, v, data, lambda d: fx_on(fx, d))
    except Exception as e:
        warn.append(f"한눈에 비교를 이번에는 만들지 못했어요 ({type(e).__name__})")
    save_charts(state, data, m5)
    before = state.get("reported", "")
    if state["last"]["US"] > before:  # 하루 한 번, 미국장까지 끝난 아침에 보고
        try:
            v["learn"] = learn.markdown(learn.analyse(STATE.parent / "learn", state["books"], cfg, state["last"]["US"]))
        except Exception as e:  # 학습이 실패해도 모의투자와 보고는 계속
            v["learn"] = ["### 학습 진행", "", f"- 이번에는 계산하지 못했어요 ({type(e).__name__}: {e})"]
        REPORT.write_text(report(v, state), encoding="utf-8")
        state["reported"] = state["last"]["US"]
        for b in state["books"].values():
            b["feed"] = []
    write(STATE, state)
    write(VIEW, v)
    print(f"{n}개 거래일 처리 완료", *warn, sep="\n")


if __name__ == "__main__":
    main()
