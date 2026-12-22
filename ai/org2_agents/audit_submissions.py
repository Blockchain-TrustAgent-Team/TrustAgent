"""只读列出 Org2 未决提交，不输出凭证或业务附件，不调用网关、不改状态。"""

import argparse
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from ai.org2_agents.transport import segment
from shared.config import ROOT, load_settings


def inspect(database):
    database = Path(database).resolve()
    if not database.is_file():
        return {"database_exists": False, "pending_operations": []}
    operations = []
    # mode=ro 不创建空数据库，也不执行 Store 的建表语句。
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        for (raw,) in db.execute("SELECT document FROM jobs ORDER BY execution_id"):
            job = json.loads(raw)
            if job["status"] in {"COMPLETED", "FAILED"}:
                continue
            r = job["request"]
            order = "/orders/" + segment(r["order_id"])
            for output in job["outputs"]:
                if not output.get("committed"):
                    operations.append(_operation(job, "EVIDENCE", output.get("submitted", False),
                        output.get("submission_key"),
                        f'{order}/evidence/{segment(output["artifact_id"])}/{output["version"]}'))
            if job.get("error_code"):
                operations.append(_operation(job, "FAILURE", job.get("failure_submitted", False),
                    job.get("failure_key"),
                    f'{order}/failures/{r["round"]}/{segment(r["subtask_id"])}/{r["attempt"]}'))
    return {"database_exists": True, "pending_operations": operations}


def _operation(job, operation, submitted, key, query):
    state = ("UNKNOWN" if key else "UNKNOWN_LEGACY") if submitted else "NOT_SUBMITTED"
    return {"execution_id": job["execution_id"], "operation": operation,
            "submission_state": state, "query_path": query}


def main():
    load_settings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=
        Path(os.getenv("ORG2_STORAGE_DIR", str(ROOT / "storage" / "org2"))) / "executions.sqlite3")
    args = parser.parse_args()
    print(json.dumps(inspect(args.database), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
