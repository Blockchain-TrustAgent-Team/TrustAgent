"""每个服务独立的执行日志。文件授权只在内存传递，不落盘。"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

from fastapi import HTTPException

from .data import canonical, sha256
from .model import ModelUnavailable
from .transport import Pending


def now():
    return datetime.now(UTC).isoformat()


class Journal:
    def __init__(self, path: Path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = path
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, idem TEXT UNIQUE, fingerprint TEXT, slot TEXT UNIQUE,
                    owner TEXT, status TEXT, doc TEXT, payload BLOB
                );
                CREATE INDEX IF NOT EXISTS jobs_by_owner ON jobs(owner, status);
                CREATE TABLE IF NOT EXISTS offers (
                    idem TEXT PRIMARY KEY, fingerprint TEXT, result TEXT
                );
            """)

    @contextmanager
    def connection(self, write=False):
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        finally:
            db.close()

    def offer(self, key, request, result):
        fingerprint = sha256(canonical(request))
        with self.connection(True) as db:
            row = db.execute("SELECT fingerprint,result FROM offers WHERE idem=?", (key,)).fetchone()
            if row:
                if row[0] != fingerprint:
                    raise HTTPException(409, "接单幂等键与原请求不符")
                return json.loads(row[1])
            db.execute("INSERT INTO offers VALUES (?,?,?)", (key, fingerprint, canonical(result)))
        return result

    def get(self, identity):
        with self.connection() as db:
            row = db.execute("SELECT doc FROM jobs WHERE id=?", (identity,)).fetchone()
        if not row:
            raise HTTPException(404, "记录不存在")
        return json.loads(row[0])

    def active(self, owner=None):
        with self.connection() as db:
            return [r[0] for r in db.execute(
                "SELECT id FROM jobs WHERE status IN ('PENDING','RUNNING') AND (? IS NULL OR owner=?)",
                (owner, owner))]

    def previous(self, order, subtask):
        with self.connection() as db:
            row = db.execute(
                "SELECT doc FROM jobs WHERE slot IN (?,?) AND status='COMPLETED'",
                (f"{order}/{subtask}/1/1", f"{order}/{subtask}/1/2")).fetchone()
        if not row:
            raise Pending("本地缺少首轮已存证成果，不能生成新的成果编号")
        return json.loads(row[0])["output"]

    def claim(self, identity, slot, owner, key, request, *, create=False):
        fingerprint = sha256(canonical([owner, request]))
        with self.connection(True) as db:
            old = db.execute("SELECT id,idem,fingerprint,doc FROM jobs WHERE id=? OR idem=? OR slot=?",
                             (identity, key, slot)).fetchall()
            if old:
                if len(old) != 1 or old[0][:3] != (identity, key, fingerprint):
                    raise HTTPException(409, "业务编号、执行轮次或幂等键已用于其他请求")
                return json.loads(old[0][3])
            if not create:
                return None
            count = db.execute(
                "SELECT count(*) FROM jobs WHERE owner IS ? AND status IN ('PENDING','RUNNING')",
                (owner,)).fetchone()[0]
            if count >= (4 if owner is None else 1):
                raise HTTPException(503, "服务忙碌")
            job = {"id": identity, "owner": owner, "request": request, "status": "PENDING",
                   "metrics": {}, "created_at": now(), "updated_at": now()}
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,NULL)",
                       (identity, key, fingerprint, slot, owner, job["status"], canonical(job)))
        return job

    def save(self, job, payload=None):
        job["updated_at"] = now()
        with self.connection(True) as db:
            db.execute("""UPDATE jobs SET status=?,doc=?,
                       payload=CASE WHEN ? THEN NULL ELSE coalesce(?, payload) END WHERE id=?""",
                       (job["status"], canonical(job), "output" in job, payload, job["id"]))

    def payload(self, identity):
        with self.connection() as db:
            return db.execute("SELECT payload FROM jobs WHERE id=?", (identity,)).fetchone()[0]


class Worker:
    def __init__(self, store, remote):
        self.store = store
        self.remote = remote
        self._running = set()
        self._lock = Lock()

    def run(self, identity, token=None):
        with self._lock:
            if identity in self._running:
                return
            self._running.add(identity)
        try:
            job = self.store.get(identity)
            if job["status"] in {"COMPLETED", "FAILED"}:
                return
            job["status"] = "RUNNING"
            job.pop("pending_reason", None)
            self.store.save(job)
            try:
                self.process(job, token)
            except (Pending, ModelUnavailable) as exc:
                job.update(status="PENDING", pending_reason=str(exc))
            except Exception as exc:  # noqa: BLE001 -- 后台任务的异常隔离边界
                # 仅记录异常类别，不能将第三方正文、凭证或本机路径带到响应中。
                job.update(status="PENDING", pending_reason=f"等待核验服务配置或文件格式（{type(exc).__name__}）")
            self.store.save(job)
        finally:
            with self._lock:
                self._running.discard(identity)

    def process(self, job, token):
        raise NotImplementedError
