"""Org4 从原始字节独立重建清洗决策与销售统计，不导入 Org2 的实现。"""
import csv
import re
from collections import Counter
from datetime import date, datetime, time
from io import BytesIO, StringIO
from zipfile import ZipFile

from openpyxl import load_workbook

COLUMNS = {"record_id", "date", "region", "product", "quantity", "amount"}
LIMIT = 2**53 - 1


def _string(cell):
    if cell is None:
        return ""
    if isinstance(cell, datetime) and cell.time() == time.min:
        cell = cell.date()
    return cell.isoformat() if isinstance(cell, date) else str(cell)


def _rows(content, filename):
    if len(content) > 10 * 1024**2:
        raise ValueError("销售表超过 10 MiB")
    if filename.lower().endswith(".csv"):
        yield from csv.reader(StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
        return
    if not filename.lower().endswith(".xlsx"):
        raise ValueError("文件应为 CSV 或单工作表 XLSX")
    with ZipFile(BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 1000 or sum(e.file_size for e in entries) > 50 * 1024**2:
            raise ValueError("工作簿超出解析限制")
        for entry in entries:
            path = entry.filename.lower()
            if "vbaproject" in path or "externallinks/" in path:
                raise ValueError("工作簿含有外链或宏")
            if path.endswith((".xml", ".rels")):
                raw = archive.read(entry).replace(b"\0", b"").upper()
                if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                    raise ValueError("拒绝解析 XML 实体")
    book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    try:
        if len(book.worksheets) != 1:
            raise ValueError("只支持单工作表")
        sheet = book.worksheets[0]
        if (sheet.max_row or 0) > 100_001 or (sheet.max_column or 0) > 6:
            raise ValueError("工作表超出行列限制")
        yield from sheet.iter_rows(values_only=True)
    finally:
        book.close()


def records(content: bytes, filename: str) -> list[dict]:
    reader = _rows(content, filename)
    try:
        header = tuple(next(reader, ()))
        if len(header) != 6 or set(header) != COLUMNS:
            raise ValueError("销售明细表头不符")
        rows = []
        for values in reader:
            if len(rows) >= 100_000 or len(values) > 128:
                raise ValueError("销售表行列过多")
            row = [_string(cell) for cell in values]
            if any(len(cell) > 4096 for cell in row):
                raise ValueError("单元格过长")
            item = dict(zip(header, row))
            if len(row) > 6:
                item["extra_values"] = row[6:]
            rows.append(item)
        return rows
    finally:
        reader.close()


def _fen(text):
    # 分隔整数和小数部分，避免浮点舍入。
    whole, _, cents = text.partition(".")
    return int(whole) * 100 + int(cents.ljust(2, "0"))


def _invalid(row):
    if row.keys() != COLUMNS or not all(row.values()):
        return "MISSING_OR_EXTRA_FIELD"
    if any(s.strip() != s or s[0] in "=+-@" for s in row.values()):
        return "UNSAFE_OR_PADDED_VALUE"
    try:
        if date.fromisoformat(row["date"]).isoformat() != row["date"]:
            return "INVALID_DATE"
    except ValueError:
        return "INVALID_DATE"
    if not re.fullmatch("[1-9][0-9]{0,15}", row["quantity"]) or int(row["quantity"]) > LIMIT:
        return "INVALID_QUANTITY"
    if (not re.fullmatch(r"(0|[1-9][0-9]{0,13})(\.[0-9]{1,2})?", row["amount"])
            or _fen(row["amount"]) > LIMIT):
        return "INVALID_AMOUNT"
    return None


def recalculate(content: bytes, filename: str):
    rows = records(content, filename)
    first, conflicts = {}, set()
    for number, row in enumerate(rows):
        key = row.get("record_id")
        if key and rows[first.setdefault(key, number)] != row:
            conflicts.add(key)
    valid, changes = [], []
    for number, row in enumerate(rows):
        key = row.get("record_id")
        reason = "ID_CONFLICT" if key in conflicts else _invalid(row)
        if not reason and number != first[key]:
            reason = "EXACT_DUPLICATE"
        if reason:
            changes.append({"row_number": number + 2, "reason": reason, "values": row})
        else:
            valid.append(row)
    log = {"input_rows": len(rows), "valid_rows": len(valid), "excluded_rows": len(changes),
               "changes": changes, "reason_counts": dict(Counter(item["reason"] for item in changes))}
    return valid, log


def aggregate(valid):
    months, regions, units = Counter(), Counter(), Counter()
    for row in valid:
        value = _fen(row["amount"])
        months[row["date"][:7]] += value
        regions[row["region"]] += value
        units[row["product"]] += int(row["quantity"])
    total = sum(regions.values())
    if total > LIMIT or max(units.values(), default=0) > LIMIT:
        raise ValueError("销售汇总超出安全整数范围")
    dates = [r["date"] for r in valid]
    return {
        "currency": "CNY", "total_fen": total, "valid_rows": len(valid),
        "date_range": {"start": min(dates, default=None), "end": max(dates, default=None)},
        "monthly": [{"month": m, "amount_fen": months[m]} for m in sorted(months)],
        "regions": [{"region": r, "amount_fen": regions[r]} for r in sorted(regions)],
        "top_products": [{"product": p, "quantity": units[p]}
                         for p in sorted(units, key=lambda p: (-units[p], p))[:5]],
    }
