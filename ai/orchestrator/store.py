"""调度服务自己的 SQLite 状态；不连接其他服务数据库。单进程运行。"""
import json
import sqlite3
from pathlib import Path

from ai.orchestrator.protocol import Error, digest


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS records (kind TEXT, id TEXT, body TEXT NOT NULL, PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS requests (operation TEXT, key TEXT, hash TEXT, resource TEXT,
                PRIMARY KEY(operation,key));
        """)

    def get(self, kind, identity):
        row = self.db.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, identity)).fetchone()
        if not row:
            raise Error(404, "记录不存在")
        return json.loads(row[0])

    def put(self, kind, identity, body):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO records VALUES (?,?,?)", (kind, identity, json.dumps(body, ensure_ascii=False)))

    def all(self, kind):
        return [json.loads(r[0]) for r in self.db.execute("SELECT body FROM records WHERE kind=?", (kind,))]

    def claim(self, operation, key, request, kind, identity, initial):
        hashed = digest(request)
        with self.db:
            row = self.db.execute("SELECT hash,resource FROM requests WHERE operation=? AND key=?", (operation, key)).fetchone()
            if row:
                if row[0] != hashed:
                    raise Error(409, "相同幂等键的参数发生变化")
                return self.get(kind, row[1])
            exists = self.db.execute("SELECT 1 FROM records WHERE kind=? AND id=?", (kind, identity)).fetchone()
            if exists:
                raise Error(409, "业务编号已存在，请沿用原幂等键")
            self.db.execute("INSERT INTO requests VALUES (?,?,?,?)", (operation, key, hashed, identity))
            self.db.execute("INSERT INTO records VALUES (?,?,?)", (kind, identity, json.dumps(initial, ensure_ascii=False)))
        return initial

    def replay(self, operation, key, request, kind):
        row = self.db.execute("SELECT hash,resource FROM requests WHERE operation=? AND key=?", (operation, key)).fetchone()
        if not row:
            return None
        if row[0] != digest(request):
            raise Error(409, "相同幂等键的参数发生变化")
        return self.get(kind, row[1])

    def close(self):
        self.db.close()
