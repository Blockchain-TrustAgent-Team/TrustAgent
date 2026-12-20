"""可提取文字的 A4 报告。版面随选购项变化，不在此处补做未购服务。"""
from datetime import UTC, datetime
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from .chart import BLUE, INK, MUTED, RENDER_LOCK, RULE, TEAL, font_path
from .data import Analysis, Insights, display, fact_lines, money

FONT = "TrustAgentSC"
W, H = A4
LEFT = 40
RIGHT = W - LEFT
WIDTH = RIGHT - LEFT


class Sheet:
    """纵坐标从纸张上边缘开始，文字一律作为纯文本绘制。"""

    def __init__(self, out, digest, issued):
        if FONT not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(FONT, font_path()))
        self.pdf = Canvas(out, pagesize=A4, invariant=True, pageCompression=1)
        self.issued = issued.astimezone(UTC)
        self.pdf.setDateFormatter(lambda *_: self.issued.strftime("D:%Y%m%d%H%M%SZ"))
        self.pdf.setCreator("TrustAgent ReportGPT")
        self.pdf.setTitle("销售经营分析")
        self.pdf.setAuthor("TrustAgent · Org3")
        self.pdf.setSubject("analysis SHA-256 " + digest)
        self.digest = digest

    def fill(self, x, y, w, h, color):
        self.pdf.setFillColor(HexColor(color))
        self.pdf.rect(x, H - y - h, w, h, stroke=0, fill=1)

    def text(self, x, y, text, size=11, color=INK, width=None, right=False):
        if width:
            length = pdfmetrics.stringWidth(text, FONT, size)
            if length > width:
                size *= width / length
        self.pdf.setFont(FONT, size)
        self.pdf.setFillColor(HexColor(color))
        draw = self.pdf.drawRightString if right else self.pdf.drawString
        draw(x, H - y, text)

    def wrap(self, x, y, text, width, size=11, color=INK):
        line = ""
        for char in text:
            if pdfmetrics.stringWidth(line + char, FONT, size) > width:
                self.text(x, y, line, size, color)
                line = ""
                y += size * 1.65
            line += char
        self.text(x, y, line, size, color)

    def start(self, title, subtitle, page, count):
        for i, height in enumerate([6, 10, 15]):
            self.fill(LEFT + i * 5, 47 - height, 3.5, height, TEAL)
        self.text(LEFT + 22, 46, "TrustAgent", 12)
        self.text(RIGHT, 46, "智析科技   /   销售分析", 10, MUTED, right=True)
        self.fill(LEFT, 60, WIDTH, .8, RULE)
        self.text(LEFT, 104, title, 26)
        self.text(LEFT, 130, subtitle, 11, MUTED)
        self.fill(LEFT, 781, WIDTH, .8, RULE)
        self.text(LEFT, 801, f"分析摘要   {self.digest[:16]}", 9, MUTED)
        self.text(LEFT + 208, 801, self.issued.strftime("生成于   %Y-%m-%d   %H:%M UTC"), 9, MUTED)
        self.text(RIGHT, 801, f"{page:02d}   /   {count:02d}", 10, INK, right=True)

    def section(self, y, title):
        self.fill(LEFT, y - 13, 3.5, 15, TEAL)
        self.text(LEFT + 13, y, title, 15)

    def table(self, x, y, width, heading, rows):
        self.text(x, y, heading, 11, TEAL)
        self.fill(x, y + 9, width, .75, RULE)
        if not rows:
            self.text(x, y + 30, "无有效记录", 10, MUTED)
        for i, (label, value) in enumerate(rows):
            self.text(x, y + 30 + i * 24, label, 10, width=width * .44)
            self.text(x + width, y + 30 + i * 24, value, 10, width=width * .52, right=True)


def _tables(sheet, data, y):
    width = (WIDTH - 36) / 3
    sheet.table(LEFT, y, width, "月度销售额（元）", [
        (r.month, money(r.amount_fen)) for r in data.monthly[-5:]])
    sheet.table(LEFT + width + 18, y, width, "地区销售额（元）", [
        (display(r.region, 12), money(r.amount_fen)) for r in data.leaders])
    sheet.table(RIGHT - width, y, width, "商品销量（件）", [
        (display(p.product, 12), f"{p.quantity:,}") for p in data.top_products])


def _summary(sheet, data, excluded, chart, pages):
    sheet.start("销售经营分析", "数据范围    " + data.period, 1, pages)
    sheet.fill(LEFT, 154, WIDTH, 89, INK)
    for offset, label, value, width in [
        (19, "销售总额（元）", money(data.total_fen), 197),
        (254, "有效行数", f"{data.valid_rows:,}", 95),
        (388, "排除行数", f"{excluded:,}", 95),
    ]:
        sheet.text(LEFT + offset, 181, label, 10, "#C8E4EC")
        sheet.text(LEFT + offset, 219, value, 23, "#FFFFFF", width=width)
    for offset in (233, 365):
        sheet.fill(LEFT + offset, 174, .6, 49, "#496177")
    if chart:
        sheet.section(282, "销售分布")
        sheet.pdf.drawImage(ImageReader(BytesIO(chart)), LEFT - 10, H - 635,
                            width=WIDTH + 20, height=(WIDTH + 20) * 7 / 11)
    else:
        sheet.section(292, "分组明细")
        _tables(sheet, data, 331)
        sheet.text(LEFT, 499, "月度列示最近五个有记录月份，地区和商品按对应指标列示前五。", 10, MUTED)
        sheet.section(543, "关键数字")
        for i, fact in enumerate(list(fact_lines(data).values())[-3:]):
            sheet.text(LEFT, 572 + i * 24, fact, width=WIDTH)
    y = 667
    sheet.fill(LEFT, y, WIDTH, 92, "#EFF6F7")
    sheet.text(LEFT + 15, y + 23, "统计口径与限制", 11, TEAL)
    sheet.text(LEFT + 15, y + 46, "销售额按明细金额汇总，商品按销量排名。统计仅覆盖有效记录，不含退货。", 10)
    note = "记录未必覆盖完整月份，不能据此推断长期趋势或利润变化。"
    if not data.valid_rows:
        note = "原表没有可用于统计的有效记录，不能据此判断经营表现。"
    sheet.text(LEFT + 15, y + 66, note, 10)
    sheet.pdf.showPage()


def _advice(sheet, data, advice):
    sheet.start("经营建议", "以下建议以本期统计为依据，执行前还需核对库存、成本和渠道信息。", 2, 2)
    for i, (fact, action) in enumerate(advice.entries(data)):
        y = 172 + i * 122
        sheet.text(LEFT, y, f"0{i + 1}", 16, BLUE)
        sheet.text(LEFT + 38, y, fact, 11, TEAL, width=WIDTH - 38)
        sheet.wrap(LEFT + 38, y + 26, action, WIDTH - 38, 11)
        sheet.fill(LEFT, y + 91, WIDTH, .6, RULE)
    sheet.section(557, "数据依据")
    _tables(sheet, data, 590)
    sheet.text(LEFT, 757, "月度列示最近五个有记录月份，地区和商品按对应指标列示前五。", 9, MUTED)
    sheet.pdf.showPage()


def report_pdf(data: Analysis, digest: str, excluded: int, chart: bytes | None = None,
               advice: Insights | None = None, *, issued: datetime | None = None) -> bytes:
    """调用方先检查附件与分析版本。固定渲染使同一份输入可复现。"""
    with RENDER_LOCK:
        out = BytesIO()
        sheet = Sheet(out, digest, issued or datetime.now(UTC))
        _summary(sheet, data, excluded, chart, 2 if advice else 1)
        if advice:
            _advice(sheet, data, advice)
        sheet.pdf.save()
        return out.getvalue()
