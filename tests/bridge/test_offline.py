"""不依赖数据库、网络或登录信息的 04 契约测试。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from backend.app.domain.common import Error
from backend.app.integrations import access, remote, storage
from backend.app.services.quotes import proposals


class Offline(unittest.TestCase):
    def test_each_sample(self):
        for name in ("sales.csv", "sales.xlsx"):
            data = (Path("datasets/sales") / name).read_bytes()
            info = storage.inspect_bytes(name, data, "input")
            self.assertEqual(info["precheck"], dict(rows=5, duplicates=1, invalid_rows=0, conflicting_ids=0))
            self.assertEqual(len(info["sha256"]), 64)

    def test_reject(self):
        for name in ("../a.csv", "x.xlsx", "unknown.csv", "x.exe", "a\\b.csv", "a\n.csv"):
            with self.assertRaises(Error):
                storage.inspect_bytes(name, b"invalid", "input")

    def test_storage(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, STORAGE_DIR=tmp):
            key = storage.store(b"ok")
            self.assertEqual(storage.read(key, storage.hashlib.sha256(b"ok").hexdigest()), b"ok")
            Path(tmp, key).write_bytes(b"bad")
            for k in (key, "../secret"):
                with self.assertRaises(Error):
                    storage.read(k, storage.hashlib.sha256(b"ok").hexdigest())

    def test_grants(self):
        with patch.dict(os.environ, FILE_GRANT_SECRET="a"*40, EVENT_TOKEN="b"*40):
            token = access.issue("child", "EXE-1")
            self.assertEqual(access.parse(token), access.Grant("child", "EXE-1"))
            with self.assertRaises(Error):
                access.parse(token.replace("EXE-1", "EXE-2"))
            with patch.object(access.time, "time", return_value=10**11), self.assertRaises(Error):
                access.parse(token)
            with self.assertRaises(Error):
                access.check_sender(token)

    def test_plan(self):
        sample = json.loads(Path("docs/examples/plan.json").read_text(encoding="utf8"))
        parts = remote.plan_result(sample, "TSK-001", "PLN-001", 1)
        self.assertEqual(len(proposals(parts)), 5)
        with self.assertRaises(Error):
            remote.plan_result(sample, "TSK-001", "PLN-001", 2)

    def test_no_auto_repeat(self):
        with patch.dict(os.environ, ORCHESTRATOR_TOKEN="a"*40, ORCHESTRATOR_URL="http://localhost:8001"), \
                patch.object(remote.http.client, "HTTPConnection") as client:
            conn = client.return_value
            conn.getresponse.side_effect = TimeoutError()
            with self.assertRaises(Error) as error:
                remote.call("ORCHESTRATOR", "/plans", body={"x":1}, key="k")
            self.assertEqual(error.exception.status, 503)
            conn.request.assert_called_once()
            self.assertEqual(conn.request.call_args.args[1], "/api/v1/plans")
            self.assertEqual(conn.request.call_args.args[3]["Idempotency-Key"], "k")

    def test_registry_rejects_wrong_org(self):
        actor = Mock(user_id="USR-003", org_id="ORG-002")
        payload = dict(agent_id="AGT-1", price=10, org_id="ORG-002")
        tx = dict(validation_status="VALID", tx_id="TX-1", business_id="AGT-1", tx_type="UpdateAgentPrice")
        with patch.object(remote, "call", side_effect=[tx, dict(payload, org_id="ORG-003")]):
            with self.assertRaises(Error):
                remote.RegistryAdapter().lookup(actor, "key", "UpdateAgentPrice", payload, "TX-1")

    def test_wrong_agent(self):
        with patch.object(remote, "call", return_value={"agent_id":"AGT-2", "status":"AVAILABLE",
                                                         "org_id": "ORG-002"}):
            with self.assertRaises(Error):
                remote.agent_state("ORG-002", "AGT-1")

    def test_invalid_gateway_config(self):
        for value in ("http://localhost:bad", "http://[", "http://user@host", "http://host:65536"):
            with self.subTest(value=value), patch.dict(os.environ, BLOCKCHAIN_GATEWAY_URL=value):
                with self.assertRaises(Error) as failure:
                    remote.service_url(remote.GATEWAY)
                self.assertEqual(failure.exception.status, 503)

    def test_boolean_revision_is_not_version_one(self):
        data = {"task_id": "TSK-1", "plan_id": "PLN-1", "task_revision": True, "subtasks": []}
        with self.assertRaises(Error):
            remote.plan_result(data, "TSK-1", "PLN-1", 1)

    def test_reject_unverified_transaction(self):
        for state in ("UNKNOWN", "PENDING", "INVALID"):
            with self.subTest(state=state), patch.object(remote, "call", return_value={
                    "tx_id": "TX-1", "validation_status": state}):
                with self.assertRaises(Error):
                    remote.verify_tx("TX-1")

    def test_nonfinite_reply_is_not_a_success(self):
        with patch.dict(os.environ, ORCHESTRATOR_TOKEN="a"*40, ORCHESTRATOR_URL="http://localhost:8001"), \
                patch.object(remote.http.client, "HTTPConnection") as client:
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"price":NaN}'
            with self.assertRaises(Error) as failure:
                remote.call("ORCHESTRATOR", "/plans/PLN-1")
            self.assertEqual(failure.exception.status, 503)
