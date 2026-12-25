"""本机私有存储。原件按原始字节保存，路径永远由后端分配。"""
import csv
import hashlib
import io
from itertools import chain
import os
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from backend.app.domain.artifacts import KINDS as KINDS
from backend.app.domain.common import Error

MAX_BYTES = 16 * 1024 * 1024
COLUMNS = ("record_id", "date", "region", "product", "quantity", "amount")
MEDIA = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv", ".md": "text/markdown", ".txt": "text/plain",
    ".pdf": "application/pdf", ".png": "image/png", ".json": "application/json",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}
FORMATS = {
    "attachment": set(MEDIA),
    "input": {".csv", ".xlsx"}, "cleaned_table": {".csv", ".xlsx"},
    "change_log": {".json", ".csv", ".xlsx", ".txt"}, "analysis": {".json"},
    "chart": {".png", ".jpg", ".jpeg"}, "insight": {".md", ".txt", ".json"},
    "report": {".pdf"},
}


def inspect_bytes(filename, data, kind):
    if not filename or len(filename) > 255 or re.search(r'[\\/:\x00-\x1f\x7f]', filename):
        raise Error(422, "文件名无效", 7001)
    suffix = Path(filename).suffix.lower()
    if suffix not in FORMATS.get(kind, set()) or not data or len(data) > MAX_BYTES:
        raise Error(422, "文件类型或大小不符合要求", 7001)
    info = dict(filename=filename, size_bytes=len(data), mime_type=MEDIA[suffix],
                sha256=hashlib.sha256(data).hexdigest())
    if kind in ('input', 'attachment') and suffix in ('.csv', '.xlsx'):
        try:
            rows = _rows(data, suffix)
            header = next(rows, ())
            names = [str(c).strip() for c in header]
            if kind == 'input' or all(names.count(k) == 1 for k in COLUMNS):
                info['precheck'] = _check_rows(chain([header], rows))
            else:
                if len(header) > 128:
                    raise Error(422, '表格附件最多支持 128 列', 7001)
                count = 0
                for count, row in enumerate(rows, 1):
                    if count > 100000 or len(row) > 128:
                        raise Error(422, '表格附件最多支持 10 万行、128 列', 7001)
                info['precheck'] = {'rows': count, 'sales_table': False}
        except Error:
            raise
        except Exception as exc:
            raise Error(422, "无法解析表格，请检查编码和文件格式", 7001) from exc
    return info


def _rows(data, suffix):
    if suffix == ".csv":
        yield from csv.reader(io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig"),
                              strict=True)
        return
    from openpyxl import load_workbook

    with ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 512 or sum(f.file_size for f in members) > 40 * 1024**2:
            raise Error(422, "工作簿解压后过大", 7001)
        for f in members:
            if f.filename.endswith((".xml", ".rels")):
                xml = archive.read(f).replace(b"\0", b"").upper()
                if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
                    raise BadZipFile()
    book = load_workbook(io.BytesIO(data), read_only=True, keep_links=False, data_only=True)
    try:
        table = book.worksheets[0]
        table.reset_dimensions()
        yield from table.iter_rows(values_only=True)
    finally:
        book.close()


def _check_rows(rows):
    header = [str(c).strip() for c in next(rows, ())]
    if len(header) > 128 or any(header.count(key) != 1 for key in COLUMNS):
        raise Error(422, "销售表需包含唯一的 " + ", ".join(COLUMNS), 7001)
    positions = [header.index(key) for key in COLUMNS]
    seen, ids, conflicts = set(), {}, set()
    duplicates = invalid = count = 0
    for count, row in enumerate(rows, 1):
        if count > 100000 or len(row) > 128:
            raise Error(422, "销售表最多支持 10 万行、128 列", 7001)
        values = tuple(str(row[i]).strip() if i < len(row) and row[i] is not None
                       else "" for i in positions)
        key, day, region, product, qty, amount = values
        if values in seen:
            duplicates += 1
            continue
        seen.add(values)
        if key in ids and ids[key] != values:
            conflicts.add(key)
        ids[key] = values
        try:
            if day.endswith(" 00:00:00"):
                day = day[:10]
            valid = (all(values) and date.fromisoformat(day).isoformat() == day
                     and re.fullmatch(r"[0-9]+", qty) and int(qty) > 0
                     and re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", amount)
                     and Decimal(amount) >= 0)
        except (ValueError, InvalidOperation):
            valid = False
        invalid += int(not valid)
    return {"rows": count, "duplicates": duplicates, "invalid_rows": invalid,
            "conflicting_ids": len(conflicts)}


def directory():
    root = Path(os.getenv("STORAGE_DIR") or "./storage").resolve()
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix":
            info = root.stat()
            # 配置可能误指向共享目录，不直接 chmod 管理员指定的路径。
            if info.st_uid != os.geteuid() or info.st_mode & 0o777 != 0o700:
                raise Error(503, "STORAGE_DIR 须由后端运行用户持有，权限须为 0700", 7001)
    except OSError as exc:
        raise Error(503, "无法访问文件存储目录", 7001) from exc
    return root


def store(data):
    key = uuid4().hex
    path = directory() / key
    # 在创建时限制权限，保留独占创建语义，避免先写入再修改权限的窗口。
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as out:
        try:
            out.write(data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    return key


def read(key, expected):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise Error(404, "文件不可用", 7002)
    path = directory() / key
    if path.is_symlink() or not path.is_file():
        raise Error(404, "文件不可用", 7002)
    with path.open("rb") as src:
        data = src.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != expected:
        raise Error(409, "原件摘要不一致", 7005)
    return data
