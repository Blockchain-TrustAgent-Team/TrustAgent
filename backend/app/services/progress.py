"""HTTP 补查与 WebSocket 共用的事件公开字段。"""

from backend.app.domain.common import Json

PUBLIC = {
    "order_id",
    "plan_id",
    "agent_id",
    "subtask_id",
    "parent_execution_id",
    "execution_id",
    "artifact_id",
    "file_id",
    "round",
    "attempt",
    "version",
    "kind",
    "progress",
    "duration_ms",
    "error_code",
    "failure_tx_id",
    "tx_id",
    "escrow_tx_id",
    "settlement_tx_id",
    "refund_reason",
    "refund_tx_id",
    "total_amount",
    "review_id",
    "status",
    "sha256",
}


def view(row: Json) -> Json:
    visible = {
        key: value
        for key, value in (row["payload"] or {}).items()
        if key in PUBLIC
        and isinstance(value, (str, int, float))
        and len(str(value)) <= 256
    }
    return {
        **{
            key: row[key]
            for key in (
                "event_id",
                "task_id",
                "execution_id",
                "seq",
                "event_type",
                "occurred_at",
            )
        },
        "message": row["event_type"],
        "payload": visible,
    }
