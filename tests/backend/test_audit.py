import asyncio
from contextlib import contextmanager
from inspect import signature
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock

from backend.app.domain.common import Actor, Error
from backend.app.services.audit import audit, logger, request_context, request_id
from backend.app.services.results import VerifiedResult
from backend.app.services.tasks import Tasks


class AuditTests(TestCase):
    def test_business_ids_only(self):
        @audit("task.confirm")
        def confirm(actor, key, task_id):
            return {"order_id": "ORD-5", "access_token": "secret-token"}

        buyer = Actor("USR-1", "ORG-1", "CLIENT", session_id="secret-session")
        self.assertEqual(signature(confirm), signature(confirm.__wrapped__))
        with self.assertLogs(logger, "INFO") as logs:
            result = confirm(actor=buyer, key="secret-key", task_id="TSK-1")
        self.assertEqual(result["access_token"], "secret-token")
        (line,) = logs.output
        self.assertIn("user_id=USR-1", line)
        self.assertIn("task_id=TSK-1 order_id=ORD-5", line)
        self.assertIn("outcome=ok duration_ms=", line)
        self.assertNotIn("secret", line)

    def test_internal_result_uses_only_business_ids(self):
        @audit("order.apply")
        def apply(result):
            return False

        result = VerifiedResult("ORD-2", "TSK-3", "secret", 25, "ESCROW", "UNKNOWN")
        with self.assertLogs(logger, "INFO") as logs:
            self.assertFalse(apply(result))
        (line,) = logs.output
        self.assertIn("task_id=TSK-3 order_id=ORD-2", line)
        self.assertNotIn("secret", line)

    def test_error_is_propagated_without_logging_its_message_or_inputs(self):
        error = Error(403, "secret-error", 1003)

        @audit("task.edit")
        def edit(actor, key, task_id):
            raise error

        with self.assertLogs(logger, "INFO") as logs:
            with self.assertRaises(Error) as caught, request_context(lambda: "x\ny"):
                edit(Actor("USR-1", "ORG-1", "CLIENT"), "secret-key", "TSK-1\nx=1")
        self.assertIs(caught.exception, error)
        (line,) = logs.output
        self.assertIn("request_id=- user_id=USR-1", line)
        self.assertIn("outcome=error_1003", line)
        self.assertNotRegex(line, "secret|TSK-|\n")
        self.assertEqual(request_id(), "-")

    def test_audit_runs_after_transaction_exit(self):
        unit = SimpleNamespace(tasks=Mock(), requests=Mock(), files=Mock())
        unit.requests.claim.return_value = None
        unit.tasks.get.return_value = {"task_id": "TSK-uncommitted"}

        @contextmanager
        def transaction():
            yield unit
            raise Error(409, "secret", 2000)

        with self.assertLogs(logger, "INFO") as logs, self.assertRaises(Error):
            Tasks(transaction).create(
                Actor("USR-1", "ORG-1", "CLIENT"),
                "secret",
                title="demo",
                description="demo",
                task_type="DATA_ANALYSIS",
                requirements=[],
                file_ids=["FIL-1"],
            )
        (line,) = logs.output
        self.assertIn("operation=task.create", line)
        self.assertIn("outcome=error_2000", line)
        self.assertNotRegex(line, "secret|TSK-uncommitted|outcome=ok")

    def test_external_status_is_not_logged_as_success(self):
        @audit("RegisterAgent")
        def register():
            return {"status": "INVALID", "tx_id": "secret-tx"}

        with self.assertLogs(logger, "INFO") as logs:
            register()
        self.assertIn("outcome=invalid", logs.output[0])
        self.assertNotIn("secret", logs.output[0])

    def test_concurrent_requests_and_thread_pool(self):
        async def read(label):
            with request_context(lambda: label):
                await asyncio.sleep(0)
                return await asyncio.to_thread(request_id)

        async def run():
            with request_context(lambda: "outer"):
                ids = await asyncio.gather(read("first"), read("second"))
                self.assertEqual(request_id(), "outer")
                return ids

        self.assertEqual(asyncio.run(run()), ["first", "second"])
        self.assertEqual(request_id(), "-")


def test_http_and_sync_service_share_generated_id(monkeypatch, caplog):
    from fastapi.testclient import TestClient

    from backend.app.core.wiring import get_auth
    from backend.app.main import app

    class FailedLogin:
        @audit("login")
        def login(self, username, password, key):
            if username == "denied":
                raise Error(401, "secret-denial", 1001)
            raise RuntimeError("secret-error")

    monkeypatch.setitem(app.dependency_overrides, get_auth, FailedLogin)
    with TestClient(app, raise_server_exceptions=False) as http:
        response = http.post(
            "/api/v1/auth/login?debug=secret-query",
            headers={"Idempotency-Key": "secret-key", "X-Request-ID": "REQ-42"},
            json={"username": "secret-user", "password": "secret-password"},
        )
        assert response.status_code == 500
        denied = http.post(
            "/api/v1/auth/login",
            headers={"Idempotency-Key": "secret-key"},
            json={"username": "denied", "password": "secret-password"},
        )
        generated = denied.headers["X-Request-ID"]
        assert denied.status_code == 401 and denied.json()["request_id"] == generated
    events = [r.getMessage() for r in caplog.records if r.name == logger.name]
    service, failed, denial, rejected = events
    assert "operation=login request_id=REQ-42" in service
    assert "outcome=error" in service
    assert "route=login request_id=REQ-42 status=500" in failed
    assert f"request_id={generated}" in denial and "outcome=error_1001" in denial
    assert f"request_id={generated} status=401" in rejected
    assert all("duration_ms=" in line and "secret" not in line for line in events)


if __name__ == "__main__":
    main()
