"""하락장에서 현금 지키기. 네 방식과 80:20의 스윙 몫에만 씁니다.

하락장: 지수 ETF(국내 KODEX 200, 미국 VOO)의 전날 종가가 200일선 아래. 다시 위로 올라오면 끝.
하락장에는 그 시장 스윙 몫의 70% 이상을 현금으로 남깁니다. 기회는 '지수는 약해도 혼자 200일선 위에 있는 종목'만,
평소의 절반 크기로 삽니다. 이미 산 종목은 급히 팔지 않고 원래 손절·매도 규칙대로 둡니다.
모두 전날까지의 종가만 봅니다. 숫자는 config.json의 "하락장"에 있습니다.
"""
INDEX, LINE = {"KR": "069500", "US": "VOO"}, 200


def gap(b, date):
    """date 전날 종가가 200일선보다 몇 % 위인지. 자료가 모자라면 None."""
    i = int(b.idx.searchsorted(date)) - 1 if b else -1
    return None if i < LINE - 1 else float(b.c[i] / b.c[i - LINE + 1:i + 1].mean() - 1) * 100


def rule(cfg, data, mkt, date):
    """하락장이면 {"크기", "주식_한도"}, 아니면 None."""
    r = cfg.get("하락장") or {}
    g = gap(data.get(INDEX[mkt]), date) if r.get("사용") else None
    return {"크기": r["매수_크기"], "주식_한도": 1 - r["최소_현금_비중"]} if g is not None and g < 0 else None


def strong(b, date):
    g = gap(b, date)
    return g is not None and g > 0


def view(cfg, data):
    """다음 거래일에 적용될 상태."""
    out = []
    for m, name in (("KR", "국내"), ("US", "미국")):
        b = data.get(INDEX[m])
        g = gap(b, "9999-12-31") if b else None
        on = rule(cfg, data, m, "9999-12-31") is not None
        out.append({"mkt": m, "name": name, "on": on, "gap": None if g is None else round(g, 1),
                    "text": f"{name}: " + ("하락장. 현금 {:.0f}% 이상 유지, 혼자 강한 종목만 절반 크기로".format(cfg["하락장"]["최소_현금_비중"] * 100) if on else "평소대로 매수")
                    + ("" if g is None else f" (지수가 200일선보다 {g:+.1f}%)")})
    return out
