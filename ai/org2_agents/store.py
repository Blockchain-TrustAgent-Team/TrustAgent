"""Org2 自有本地执行日志；不访问其他服务数据库。"""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock


class Conflict(ValueError):
    pass


class Capacity(ValueError):
    pass


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        self.lock = RLock()
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                execution_id TEXT PRIMARY KEY, operation_key TEXT UNIQUE NOT NULL,
                slot TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL, document TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS evaluations (
                operation_key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, document TEXT NOT NULL)""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def claim(self, job, key, fingerprint):
        r = job["request"]
        slot = json.dumps([r["order_id"], r["round"], r["subtask_id"], r["attempt"]])
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT fingerprint, document, operation_key FROM jobs WHERE execution_id=? OR operation_key=? OR slot=?",
                                  (r["execution_id"], key, slot)).fetchall()
            if existing:
                if len(existing) != 1 or existing[0][0] != fingerprint or existing[0][2] != key:
                    raise Conflict("执行编号、幂等键或子任务尝试已被其他请求占用")
                return json.loads(existing[0][1]), False
            active = sum(json.loads(row[0])["status"] in {"PENDING", "RUNNING"}
                         for row in db.execute("SELECT document FROM jobs"))
            if active >= 16:
                raise Capacity("Org2 待处理执行已达 16 项，请稍后重试")
            db.execute("INSERT INTO jobs VALUES (?, ?, ?, ?, ?)",
                       (r["execution_id"], key, slot, fingerprint, json.dumps(job, ensure_ascii=False)))
        return job, True

    def evaluation(self, key, fingerprint, calculate):
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT fingerprint, document FROM evaluations WHERE operation_key=?", (key,)).fetchone()
            if existing:
                if existing[0] != fingerprint:
                    raise Conflict("同一接单幂等键的参数发生变化")
                return json.loads(existing[1])
            result = calculate()
            db.execute("INSERT INTO evaluations VALUES (?, ?, ?)", (key, fingerprint, json.dumps(result, ensure_ascii=False)))
            return result

    def save(self, job):
        with self.lock, self.connect() as db:
            db.execute("UPDATE jobs SET document=? WHERE execution_id=?",
                       (json.dumps(job, ensure_ascii=False), job["execution_id"]))

    def get(self, execution_id):
        with self.connect() as db:
            row = db.execute("SELECT document FROM jobs WHERE execution_id=?", (execution_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def unfinished(self):
        with self.connect() as db:
            rows = db.execute("SELECT document FROM jobs").fetchall()
        return [job["execution_id"] for (raw,) in rows
                if (job := json.loads(raw))["status"] in {"PENDING", "RUNNING"}]

    def previous_outputs(self, request, kind):
        """只查询本服务保存的同订单、同分工较早执行，不读取其他服务数据库。"""
        with self.connect() as db:
            rows = db.execute("SELECT document FROM jobs").fetchall()
        outputs = []
        for raw, in rows:
            job = json.loads(raw)
            old = job["request"]
            if (old["order_id"] == request["order_id"] and old["subtask_id"] == request["subtask_id"]
                    and (old["round"], old["attempt"]) < (request["round"], request["attempt"])):
                outputs.extend(o for o in job.get("outputs", []) if o.get("kind") == kind)
        return outputs
