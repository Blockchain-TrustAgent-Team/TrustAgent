"""固定版式组合图；使用离屏画布，禁止解释标签中的数学或标记语法。"""
import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import RLock

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from PIL import Image

from .data import Analysis, display, money

INK = "#15324B"
BLUE = "#235B98"
TEAL = "#007D74"
MUTED = "#50687A"
RULE = "#DCE5EC"
RENDER_LOCK = RLock()


@lru_cache(maxsize=1)
def font_path() -> str:
    fonts = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    candidates = [fonts / name for name in ("msyh.ttc", "Deng.ttf", "simhei.ttf")]
    candidates += [Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
                   Path("/usr/share/fonts/truetype/arphic/uming.ttc"),
                   Path("/System/Library/Fonts/PingFang.ttc")]
    if configured := os.getenv("REPORT_FONT_PATH"):
        candidates = [Path(configured)]
    for path in candidates:
        if path.is_file():
            return str(path.resolve())
    raise OSError("请配置支持中文的 TrueType 字体 REPORT_FONT_PATH")


def _amount(value):
    return money(value).removesuffix(".00")


def _label(ax, x, y, text, size=11, color=INK, align="left"):
    ax.text(x, y, text, fontsize=size, color=color, ha=align, va="center",
            fontproperties=FontProperties(fname=font_path()), parse_math=False)


def _bars(ax, rows, title, color, unit):
    ax.set_axis_off()
    _label(ax, 0, .93, title, 15)
    _label(ax, 1, .93, unit, 10, MUTED, "right")
    if not rows:
        _label(ax, .5, .51, "无有效记录", 12, MUTED, "center")
        return
    maximum = max(x for _, x in rows) or 1
    for i, (name, value) in enumerate(rows):
        y = .74 - i * min(.26, .64 / max(1, len(rows) - 1))
        label = _amount(value) if unit == "元" else f"{value:,}"
        _label(ax, 0, y, display(name, 18), 11)
        _label(ax, 1, y, label, 11 if len(label) <= 14 else 9, INK, "right")
        height = .045 if len(rows) < 4 else .031
        ax.barh(y - .069, 1, height=height, color="#E9F0F5")
        ax.barh(y - .069, value / maximum, height=height, color=color)
    ax.set(xlim=(0, 1), ylim=(0, 1))


def _trend(ax, data):
    rows = data.monthly[-12:]
    ax.set_axis_off()
    ax.set(xlim=(0, 1), ylim=(0, 1))
    _label(ax, 0, .94, "月度销售额", 15)
    scope = "最近 12 个有记录月份" if len(data.monthly) > 12 else "有记录月份"
    _label(ax, 1, .94, f"{scope}  /  元", 10, MUTED, "right")
    if not rows:
        _label(ax, .5, .47, "无有效记录", 12, MUTED, "center")
        return
    high = max(row.amount_fen for row in rows) or 1
    x = [.5] if len(rows) == 1 else [.065 + i * .87 / (len(rows) - 1) for i in range(len(rows))]
    y = [.19 + row.amount_fen / high * .50 for row in rows]
    for level in (.19, .44, .69):
        ax.axhline(level, color=RULE, lw=.8, zorder=0)
    ax.fill_between(x, .19, y, color="#E8F2FA")
    ax.plot(x, y, lw=2.5, color=BLUE, marker="o", markersize=8,
            markeredgecolor="white", markeredgewidth=1.5)
    factor, suffix = (100_000_000, "亿") if high >= 10**11 else (10_000, "万") if high >= 10**8 else (1, "")
    for px, py, row in zip(x, y, rows):
        amount = _amount(row.amount_fen) if factor == 1 else f"{row.amount_fen / (100 * factor):,.1f}{suffix}"
        _label(ax, px, py + .095, amount, 9 if len(rows) > 7 else 12, BLUE, "center")
        _label(ax, px, .075, row.month, 9 if len(rows) > 7 else 11, MUTED, "center")


def chart_png(data: Analysis, analysis_hash: str) -> bytes:
    with RENDER_LOCK:
        fig = Figure(figsize=(11, 7), dpi=180, facecolor="white")
        canvas = FigureCanvasAgg(fig)
        _trend(fig.add_axes((.035, .55, .93, .43)), data)
        regions = [(r.region, r.amount_fen) for r in data.leaders]
        products = [(p.product, p.quantity) for p in data.top_products]
        _bars(fig.add_axes((.035, .01, .424, .485)), regions, "地区销售额前五", TEAL, "元")
        _bars(fig.add_axes((.541, .01, .424, .485)), products, "商品销量前五", BLUE, "件")
        out = BytesIO()
        canvas.print_png(out, metadata={"analysis_sha256": analysis_hash})
        fig.clear()
        return out.getvalue()


def check_chart(content: bytes, data: Analysis, digest: str) -> None:
    """同机同字体复绘后逐像素比较，不能只信可单独篡改的图片元数据。"""
    expected = chart_png(data, digest)
    if content == expected:
        return
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("图表不是 PNG")
    with Image.open(BytesIO(content), formats=["PNG"]) as actual, Image.open(BytesIO(expected)) as ref:
        if (actual.size != ref.size or actual.mode != ref.mode or actual.is_animated
                or actual.info.get("analysis_sha256") != digest or actual.tobytes() != ref.tobytes()):
            raise ValueError("图表版本或绘制内容与统计不一致")
