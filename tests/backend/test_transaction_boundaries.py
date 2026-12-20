"""服务事务边界回归。直接用 unittest 运行，无需数据库和外部服务。"""

from contextlib import contextmanager
from inspect import signature
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock, call

from backend.app.domain.common import Actor, Error, digest
from backend.app.domain.plans import snapshot
from backend.app.services.auth import Auth, Credentials
from backend.app.services.catalog import Catalog, Registry, Verification
from backend.app.services.orders import Availability, Orders
from backend.app.services.ports import Requests
from backend.app.services.tasks import FileBinding, Tasks


class TransactionBoundaries(TestCase):
    def setUp(self):
        self.active = False
        self.receipts = {}
        self.requests = Mock(spec=Requests)
        self.requests.claim.side_effect = self.requests.replay.side_effect = self.replay
        self.requests.finish.side_effect = self.finish
        self.unit = SimpleNamespace(requests=self.requests)

    @contextmanager
    def transaction(self):
        self.assertFalse(self.active)
        self.active = True
        try:
            yield self.unit
        finally:
            self.active = False

    def replay(self, actor_id, operation, key, request_hash, business_id=None):
        self.assertTrue(self.active)
        return self.receipts.get((actor_id, operation, key))

    def finish(self, actor_id, operation, key, response, status="COMPLETED"):
        self.assertTrue(self.active)
        self.receipts[actor_id, operation, key] = response.copy()

    def test_binding_failure_rolls_back_before_retry_and_replay(self):
        events = []

        @contextmanager
        def transaction():
            events.append("begin")
            try:
                with self.transaction() as unit:
                    yield unit
            except Exception:
                events.append("rollback")
                raise
            else:
                events.append("commit")

        self.unit.tasks = Mock()
        self.unit.files = Mock(spec=FileBinding)
        self.unit.files.bind_inputs.side_effect = Error(403, "无权使用此文件", 7003)
        tasks = Tasks(transaction)
        self.assertNotIn("u", signature(tasks.create).parameters)
        arguments = dict(
            actor=Actor("USR-1", "ORG-001", "CLIENT"),
            key="key",
            title="统计",
            description="销售额",
            task_type="DATA_ANALYSIS",
            requirements=[],
            file_ids=["FIL-1"],
        )
        with self.assertRaises(Error) as failure:
            tasks.create(**arguments)
        self.assertEqual(failure.exception.code, 7003)
        self.assertEqual(events, ["begin", "rollback"])
        self.requests.finish.assert_not_called()
        self.unit.files.reset_mock(side_effect=True)
        self.unit.tasks.get.return_value = {"task_id": "TSK-1"}
        self.assertEqual(tasks.create(**arguments), tasks.create(**arguments))
        self.unit.files.bind_inputs.assert_called_once()
        self.requests.finish.assert_called_once()
        self.assertEqual(events[2:], ["begin", "commit"] * 2)

    def test_ownership_precedes_idempotency_replay(self):
        self.unit.tasks = Mock()
        self.unit.tasks.get.return_value = {"user_id": "USR-2"}
        self.receipts["USR-1", "task.cancel", "key"] = {"task_id": "TSK-1"}
        with self.assertRaises(Error) as denied:
            Tasks(self.transaction).cancel(
                Actor("USR-1", "ORG-001", "CLIENT"), "key", "TSK-1", "取消"
            )
        self.assertEqual(denied.exception.status, 403)
        self.unit.tasks.get.assert_called_once_with("TSK-1", lock=True)
        self.requests.claim.assert_not_called()
        self.unit.tasks.cancel.assert_not_called()

    def test_login_checks_password_before_replay_and_resigns_claims(self):
        self.unit.accounts = Mock()
        self.unit.accounts.credentials.return_value = {
            "user_id": "buyer", "password_hash": "encoded"
        }
        credentials = Mock(spec=Credentials)
        credentials.verify.side_effect = lambda pwd, encoded: (pwd, encoded) == (
            "test-passphrase", "encoded"
        )
        credentials.sign.side_effect = ["signed-first", "signed-replay"]
        auth = Auth(self.transaction, credentials)
        first = auth.login("buyer1", "test-passphrase", "key")
        claims = self.receipts["buyer", "login", "key"]
        self.assertEqual(set(claims), {"sub", "jti", "iat", "exp"})
        self.assertEqual(first["access_token"], "signed-first")
        before = list(self.requests.mock_calls)
        with self.assertRaises(Error) as denied:
            auth.login("buyer1", "incorrect", "key")
        self.assertEqual(denied.exception.status, 401)
        self.assertEqual(self.requests.mock_calls, before)
        second = auth.login("buyer1", "test-passphrase", "key")
        self.assertEqual(second["access_token"], "signed-replay")
        self.assertEqual(credentials.sign.call_args_list, [call(claims), call(claims)])
        self.requests.finish.assert_called_once()
        for secret in ("test-passphrase", "signed-first", "signed-replay"):
            self.assertNotIn(secret, repr(self.requests.mock_calls))

    def test_registration_timeout_only_looks_up_original_intent_outside_transaction(self):
        store = self.unit.catalog = Mock()
        registry = Mock(spec=Registry)
        service = Catalog(self.transaction, registry)
        actor = Actor("provider", "ORG-002", "PROVIDER")
        change = {}

        def start(intent_id, operation, payload):
            self.assertTrue(self.active)
            change.update(payload=payload, business_id=payload["agent_id"], tx_id=None,
                          request_hash=digest(payload), status="PENDING")

        def record(intent_id, status, tx_id, block):
            self.assertTrue(self.active)
            change.update(status=status, tx_id=tx_id)

        def submit(actor, key, operation, payload):
            self.assertFalse(self.active)
            self.assertEqual(self.receipts[actor.user_id, operation, key]["status"], "PENDING")
            raise TimeoutError

        def lookup(actor, key, operation, payload, tx_id):
            self.assertFalse(self.active)
            self.assertEqual(change["status"], "UNKNOWN")
            return Verification(payload["agent_id"], operation, digest(payload), "VALID", "tx")

        def register():
            return service.register(actor, "key", name="Demo", description="演示",
                                    capabilities=["analysis"], service_key="demo", price=90)

        store.start_change.side_effect = start
        store.record.side_effect = record
        store.change.return_value = change
        registry.submit.side_effect = submit
        registry.lookup.side_effect = lookup
        pending = register()
        self.assertEqual(pending["status"], "UNKNOWN")
        store.register.assert_not_called()
        confirmed = register()
        self.assertEqual(confirmed["agent_id"], pending["agent_id"])
        self.assertEqual(confirmed["status"], "VALID")
        self.assertEqual(register(), confirmed)
        registry.submit.assert_called_once()
        registry.lookup.assert_called_once_with(*registry.submit.call_args.args, None)
        store.start_change.assert_called_once()
        store.register.assert_called_once_with(change["payload"], "tx")

    def test_confirm_timeout_rechecks_competing_receipt_and_skips_next_verification(self):
        availability = Mock(spec=Availability)
        service = Orders(self.transaction, availability)
        actor = Actor("buyer", "ORG-001", "CLIENT")
        inputs = dict(description="统计", requirements=[], input_files=[])
        task = dict(**inputs, task_id="T", user_id="buyer", status="QUOTED", revision=1)
        item = dict(subtask_id="S", agent_id="A", org_id="ORG-002", capability="analysis",
                    price=90, dependencies=[])
        quote = snapshot(task, "P", [item])
        self.unit.tasks = Mock()
        self.unit.tasks.get.return_value = task
        self.unit.plans = Mock()
        self.unit.plans.latest.return_value = dict(
            **quote, status="QUOTED", plan_content=dict(**inputs, subtasks=[item])
        )
        self.unit.orders = Mock()
        receipt = dict(task_id="T", order_id="ORD-1", status="CONFIRMING")

        def verify(items):
            self.assertFalse(self.active)
            self.receipts["buyer", "task.confirm", "key"] = receipt
            task["status"] = "CONFIRMING"
            raise TimeoutError

        availability.verify.side_effect = verify
        for _ in range(2):
            result = service.confirm(actor, "key", "T", "P", quote["plan_hash"], 90)
            self.assertEqual(result, receipt)
        availability.verify.assert_called_once_with([item])
        self.unit.orders.accept.assert_not_called()
        self.requests.finish.assert_not_called()


if __name__ == "__main__":
    main()
