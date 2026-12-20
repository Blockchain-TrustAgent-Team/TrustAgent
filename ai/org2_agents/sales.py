"""确定性销售处理；不调用模型，不修改输入，不执行单元格公式。"""

import csv
import io
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

FIELDS = ("record_id", "date", "region", "product", "quantity", "amount")
MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 100_000
MAX_SAFE = 2**53 - 1


class DataError(ValueError):
    pass


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def text(value):
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time().isoformat() == "00:00:00" else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return "" if value is None else str(value)


def read_table(content: bytes, filename: str):
    if len(content) > MAX_BYTES:
        raise DataError("文件超过 10 MiB")
    extension = filename.rsplit(".", 1)[-1].lower()
    try:
        if extension == "csv":
            reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
            return _collect(reader)
        if extension == "xlsx":
            # 在解析 XML 前限制解压体积，拒绝宏和外链。
            with ZipFile(io.BytesIO(content)) as archive:
                if len(archive.infolist()) > 1000:
                    raise DataError("Excel 内部文件数量超过限制")
                if sum(x.file_size for x in archive.infolist()) > 50 * 1024 * 1024:
                    raise DataError("Excel 解压后超过 50 MiB")
                if any("externalLinks/" in n or "vbaProject" in n for n in archive.namelist()):
                    raise DataError("不支持含宏或外链的 Excel")
                for entry in archive.infolist():
                    if entry.filename.endswith(".xml"):
                        xml = archive.read(entry)
                        if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
                            raise DataError("Excel 不允许 XML 实体或 DTD")
            from openpyxl import load_workbook
            book = load_workbook(io.BytesIO(content), read_only=True, data_only=False, keep_links=False)
            try:
                if len(book.worksheets) != 1:
                    raise DataError("首版只支持单工作表 Excel")
                sheet = book.worksheets[0]
                if (sheet.max_column or 0) > len(FIELDS) or (sheet.max_row or 0) > MAX_ROWS + 1:
                    raise DataError("Excel 列数或行数超过限制")
                return _collect(sheet.iter_rows(values_only=True))
            finally:
                book.close()
    except DataError:
        raise
    except (UnicodeError, csv.Error, BadZipFile, ValueError, KeyError, OSError, ParseError) as exc:
        raise DataError("无法读取文件，请检查 UTF-8 CSV 或 XLSX 格式") from exc
    raise DataError("只支持 csv、xlsx，不支持旧版 xls")


def _collect(reader):
    reader = iter(reader)
    headers = next(reader, None)
    if headers is None:
        raise DataError("文件为空")
    headers = tuple(text(v) for v in headers)
    if len(headers) != len(set(headers)) or set(headers) != set(FIELDS):
        raise DataError("表头必须恰好包含：" + ", ".join(FIELDS))
    rows = []
    for number, values in enumerate(reader, 2):
        if len(rows) >= MAX_ROWS:
            raise DataError("数据超过 100000 行")
        if any(len(text(v)) > 4096 for v in values):
            raise DataError("单元格超过 4096 字符")
        raw = dict(zip(headers, (text(v) for v in values)))
        if len(values) > len(headers):
            raw["extra_values"] = [text(v) for v in values[len(headers):]]
        rows.append((number, raw, len(values) == len(headers)))
    return rows


def _validate(raw, width_ok):
    if not width_ok or any(not raw.get(k) for k in FIELDS):
        return "MISSING_OR_EXTRA_FIELD"
    if any(v != v.strip() or v.startswith(("=", "+", "-", "@", "\t", "\r")) for v in raw.values()):
        return "UNSAFE_OR_PADDED_VALUE"
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw["date"]):
            return "INVALID_DATE"
        date.fromisoformat(raw["date"])
    except ValueError:
        return "INVALID_DATE"
    if not re.fullmatch(r"[1-9][0-9]*", raw["quantity"]) or int(raw["quantity"]) > MAX_SAFE:
        return "INVALID_QUANTITY"
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,2})?", raw["amount"]):
        return "INVALID_AMOUNT"
    if Decimal(raw["amount"]) * 100 > MAX_SAFE:
        return "INVALID_AMOUNT"
    return None


def clean(rows):
    # 先检测所有同 ID 冲突，即使其中一行非法也隔离整组。
    variants = defaultdict(set)
    for _, raw, width in rows:
        if raw.get("record_id"):
            variants[raw["record_id"]].add((width, json_bytes(raw)))
    conflicts = {key for key, values in variants.items() if len(values) > 1}
    seen, valid, changes = set(), [], []
    for number, raw, width in rows:
        reason = "ID_CONFLICT" if raw.get("record_id") in conflicts else _validate(raw, width)
        fingerprint = tuple(raw.get(k) for k in FIELDS)
        if reason is None and fingerprint in seen:
            reason = "EXACT_DUPLICATE"
        if reason:
            changes.append({"row_number": number, "reason": reason, "values": raw})
        else:
            seen.add(fingerprint)
            valid.append(raw)
    return valid, {"input_rows": len(rows), "valid_rows": len(valid),
                   "excluded_rows": len(changes),
                   "reason_counts": dict(sorted(Counter(x["reason"] for x in changes).items())),
                   "changes": changes}


def cleaned_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def analyze(rows):
    # DataPro 不隐式提供未购买的清洗：脏输入应拒绝，由调度重新规划。
    valid, log = clean(rows)
    if log["excluded_rows"]:
        raise DataError("统计输入包含重复或非法行，需要先购买清洗或改传合规文件")
    monthly, regions, products = defaultdict(int), defaultdict(int), defaultdict(int)
    for row in valid:
        fen = int(Decimal(row["amount"]) * 100)
        monthly[row["date"][:7]] += fen
        regions[row["region"]] += fen
        products[row["product"]] += int(row["quantity"])
    total = sum(monthly.values())
    if total > MAX_SAFE or any(q > MAX_SAFE for q in products.values()):
        raise DataError("统计汇总超过安全整数范围")
    dates = [r["date"] for r in valid]
    return {"currency": "CNY", "total_fen": total, "valid_rows": len(valid),
            "date_range": {"start": min(dates) if dates else None, "end": max(dates) if dates else None},
            "monthly": [{"month": k, "amount_fen": v} for k, v in sorted(monthly.items())],
            "regions": [{"region": k, "amount_fen": v} for k, v in sorted(regions.items())],
            "top_products": [{"product": k, "quantity": v}
                             for k, v in sorted(products.items(), key=lambda p: (-p[1], p[0]))[:5]]}
