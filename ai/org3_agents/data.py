"""Org3 成果格式。金额只在显示时由分转换为元。"""
import hashlib
import json
import re
import unicodedata
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SAFE = 2**53 - 1
Amount = Annotated[int, Field(ge=0, le=SAFE)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Label = Annotated[str, Field(min_length=1, max_length=4096)]


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def read_json(content: bytes):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("JSON 字段重复")
        return result

    def invalid(_):
        raise ValueError("JSON 不能包含非有限数值")

    return json.loads(content.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)


def money(fen: int) -> str:
    return f"{fen // 100:,}.{fen % 100:02d}"


def display(name: str, width=16) -> str:
    """标签按中西文显示宽度截断，禁止用控制字符重排版面。"""
    clean = "".join(c if not unicodedata.category(c).startswith("C") else " " for c in name)
    for i, c in enumerate(clean):
        width -= 2 if unicodedata.east_asian_width(c) in "WFA" else 1
        if width < 0:
            return clean[:max(1, i - 3)] + "…" + clean[-2:]
    return clean


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class DateRange(Strict):
    start: str | None
    end: str | None


class Month(Strict):
    month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    amount_fen: Amount


class Region(Strict):
    region: Label
    amount_fen: Amount


class Product(Strict):
    product: Label
    quantity: int = Field(gt=0, le=SAFE)


class Analysis(Strict):
    currency: Literal["CNY"]
    total_fen: Amount
    valid_rows: int = Field(ge=0, le=100_000)
    date_range: DateRange
    monthly: list[Month] = Field(max_length=100_000)
    regions: list[Region] = Field(max_length=100_000)
    top_products: list[Product] = Field(max_length=5)
    source_sha256: Digest | None = None

    @model_validator(mode="after")
    def verify(self):
        start, end = self.date_range.start, self.date_range.end
        groups = (self.monthly, self.regions, self.top_products)
        if not self.valid_rows:
            if any(groups) or self.total_fen or start is not None or end is not None:
                raise ValueError("空表不能出现销售统计")
            return self
        if not all(groups) or any(len(group) > self.valid_rows for group in groups):
            raise ValueError("统计分组缺失或超出有效行数")
        for day in (start, end):
            if not day or date.fromisoformat(day).isoformat() != day:
                raise ValueError("日期无效")
        months = [r.month for r in self.monthly]
        regions = [r.region for r in self.regions]
        products = [(-r.quantity, r.product) for r in self.top_products]
        if (start > end or start[:7] != months[0] or end[:7] != months[-1]
                or months != sorted(set(months)) or regions != sorted(set(regions))
                or len({p.product for p in self.top_products}) != len(products)
                or products != sorted(products)):
            raise ValueError("日期、分组顺序或商品排名无效")
        if any(sum(r.amount_fen for r in rows) != self.total_fen for rows in groups[:2]):
            raise ValueError("分组合计与总销售额不符")
        return self

    @property
    def period(self) -> str:
        return f"{self.date_range.start} 至 {self.date_range.end}" if self.valid_rows else "无有效日期"

    @property
    def leaders(self):
        return sorted(self.regions, key=lambda row: -row.amount_fen)[:5]


def excluded_rows(changes: dict, valid_rows: int) -> int:
    n, skipped = changes.get("input_rows"), changes.get("excluded_rows")
    if (type(n) is not int or type(skipped) is not int or not 0 <= skipped <= n <= 100_000
            or n - skipped != valid_rows or type(changes.get("valid_rows")) is not int
            or changes["valid_rows"] != valid_rows or len(changes.get("changes", [])) != skipped):
        raise ValueError("清洗记录与分析行数不符")
    return skipped


def fact_lines(data: Analysis) -> dict[str, str]:
    """按指标组织建议依据，显示在文件中的数值由程序填入。"""
    def plain(label):
        # 避免把原表中的 HTML、链接等作为 Markdown 输出。
        return display(label, 24).translate(str.maketrans("<>[]*_#\x60\\", "＜＞［］＊＿＃｀＼"))

    facts = {"total": f"有效记录 {data.valid_rows:,} 行，销售额 {money(data.total_fen)} 元。"}
    if data.monthly:
        last = data.monthly[-1]
        facts["period"] = f"{last.month} 销售额 {money(last.amount_fen)} 元。"
        if len(data.monthly) > 1:
            first = data.monthly[-2]
            facts["period"] = f"{first.month} 销售额 {money(first.amount_fen)} 元，" + facts["period"]
        top = data.leaders[0]
        facts["region"] = f"销售额最高的地区为{plain(top.region)}，销售额 {money(top.amount_fen)} 元。"
        best = data.top_products[0]
        facts["product"] = f"销量排名首位的商品为 {plain(best.product)}，销量 {best.quantity:,} 件。"
    return facts


class Advice(Strict):
    basis: Literal["total", "period", "region", "product"]
    action: str = Field(min_length=8, max_length=96, pattern=r"^[\p{Han}，。、；：！？（）“”‘’]+$")

    @field_validator("action", mode="before")
    @classmethod
    def punctuation(cls, value):
        if isinstance(value, str):
            return value.translate(str.maketrans(",.;:!?()", "，。；：！？（）", " "))
        return value

    @field_validator("action")
    @classmethod
    def no_claims(cls, value):
        if re.search(r"百分之|[零〇一二三四五六七八九十百千万亿两]+[元件倍成行]", value):
            raise ValueError("建议不能自行提供统计数字")
        return value


class Insights(Strict):
    suggestions: list[Advice] = Field(min_length=1, max_length=3)

    def entries(self, data: Analysis):
        facts = fact_lines(data)
        keys = {s.basis for s in self.suggestions}
        if (len(keys) != len(self.suggestions) or not keys <= facts.keys()
                or len({s.action for s in self.suggestions}) < len(keys)):
            raise ValueError("经营建议引用了重复或不存在的指标")
        return [(facts[s.basis], s.action) for s in self.suggestions]

    def markdown(self, data: Analysis, digest: str) -> bytes:
        blocks = ["# 经营建议"]
        for i, (fact, action) in enumerate(self.entries(data), 1):
            blocks.append(f"## 建议 {i}\n\n{fact}\n\n{action}")
        blocks.append(f"分析摘要 SHA-256  {digest}")
        return ("\n\n".join(blocks) + "\n").encode("utf-8")

    @classmethod
    def parse(cls, raw: bytes, data: Analysis, digest: str):
        if len(raw) > 8192:
            raise ValueError("经营建议过长")
        facts = {fact: key for key, fact in fact_lines(data).items()}
        rows = re.findall(r"## 建议 [1-3]\n\n([^\n]+)\n\n([^\n]+)", raw.decode("utf-8"))
        result = cls(suggestions=[Advice(basis=facts.get(fact), action=action) for fact, action in rows])
        if result.markdown(data, digest) != raw:
            raise ValueError("经营建议的分析版本或数值依据不一致")
        return result
