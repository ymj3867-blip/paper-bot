"""날마다 번 돈·잃은 돈과 자본 추이를 네 방식으로 나란히 정리합니다."""
from engine import BOOKS


def rows(books, start):
    """[(날짜, {방식: (그날 손익, 그날 자본)})]. 어제 자본에 그날 손익을 더하면 그날 자본입니다."""
    out, before = {}, {}
    for key in BOOKS:
        before[key] = start
        for d, v in books[key]["equity"]:
            out.setdefault(d, {})[key] = (v - before[key], v)
            before[key] = v
    return sorted(out.items())


def markdown(books, start, image):
    data = rows(books, start)
    names = [BOOKS[k]["name"] for k in BOOKS]
    md = ["", "---", "", "## 마지막 장 · 네 방식 하루 손익 비교", ""]
    if image:
        md += [f"![0원을 기준으로 위는 번 날, 아래는 잃은 날]({image})", ""]
    md += ["칸마다 위는 그날 손익, 아래는 그날까지의 내 자본입니다. (최근 10일)", "",
           "| 날짜 | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names),
           "| 시작 | " + " | ".join(f"{start:,}원" for _ in names) + " |"]
    for d, x in data[-10:]:
        md.append(f"| {d[5:]} | " + " | ".join(f"**{x[k][0]:+,}**<br>{x[k][1]:,}원" if k in x else "-" for k in BOOKS) + " |")
    if data:
        total = {k: books[k]["equity"][-1][1] - start for k in BOOKS if books[k]["equity"]}
        good = {k: sum(x[k][0] > 0 for _, x in data if k in x) for k in BOOKS}
        bad = {k: sum(x[k][0] < 0 for _, x in data if k in x) for k in BOOKS}
        md.append("| **누적** | " + " | ".join(f"**{total.get(k, 0):+,}원**" for k in BOOKS) + " |")
        md.append("| 번 날 / 잃은 날 | " + " | ".join(f"{good[k]} / {bad[k]}" for k in BOOKS) + " |")
    return md


def picture(books, start, path):
    """0 기준 막대그래프 4개를 그림 한 장으로. 글꼴이나 패키지가 없으면 건너뜁니다."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
        have = {f.name for f in font_manager.fontManager.ttflist}
        font = next((f for f in ("NanumGothic", "Noto Sans CJK KR", "Noto Sans CJK JP", "Malgun Gothic") if f in have), None)
        if not font:
            return False
        plt.rcParams.update({"font.family": font, "axes.unicode_minus": False})
        data = rows(books, start)[-60:]
        if not data:
            return False
        fig, axes = plt.subplots(4, 1, figsize=(8, 10), sharex=True, sharey=True, layout="constrained")
        top = max(abs(p) for _, x in data for p, _ in x.values()) * 1.15 or 1
        for ax, key in zip(axes, BOOKS):
            v = [x.get(key, (0, 0))[0] for _, x in data]
            ax.bar(range(len(v)), v, width=0.6, color=["#c92f30" if p > 0 else "#1b64be" for p in v])
            ax.axhline(0, color="#191919", linewidth=1)
            last = books[key]["equity"][-1][1]
            ax.set_title(f"{BOOKS[key]['name']}   자본 {last:,}원 ({last - start:+,}원)", loc="left", fontsize=13)
            ax.set_ylim(-top, top)
            ax.set_xlim(-0.7, max(len(v), 5) - 0.3)
            ax.yaxis.set_major_formatter(lambda y, _: f"{y / 10000:+.0f}만" if y else "0")
            ax.yaxis.set_major_locator(plt.MaxNLocator(5, symmetric=True))
            ax.grid(axis="y", color="#e4e4e0", linewidth=0.8)
            ax.set_axisbelow(True)
            ax.spines[["top", "right", "left", "bottom"]].set_visible(False)
            ax.tick_params(length=0, colors="#666666")
        step = max(1, len(data) // 8)
        axes[-1].set_xticks(range(0, len(data), step), [d[5:] for d, _ in data][::step])
        fig.suptitle("하루 손익, 최근 60거래일 (빨강: 번 날, 파랑: 잃은 날)", x=0.01, ha="left", fontsize=15)
        path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(path, dpi=110)
        plt.close(fig)
        return True
    except ImportError:
        return False
