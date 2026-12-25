"""不依赖数据库、网络或登录信息的 04 契约测试。"""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from backend.app.domain.common import Error
from backend.app.integrations import access, remote, storage
from backend.app.services.quotes import proposals


class Offline(unittest.TestCase):
    def test_evidence_receipt_keeps_original_order_reference(self):
        tid = "a" * 64
        original = dict(business_id="ORD-1", original_tx_id=tid, validation_status="VALID",
                        recovery_status="CONFIRMED", automatic_resubmit_allowed=False, block_number="3")
        tx = dict(tx_id=tid, business_id="ART-1", tx_type="SubmitEvidence", original_receipt=original,
                  chaincode_business_id="ORD-1", business_reference_source="LOCAL_REQUEST",
                  business_refs=dict(order_id="ORD-1", artifact_id="ART-1"))
        self.assertEqual(remote.receipt_id(tx, "ART-1"), tid)
        for change in (dict(business_refs=dict(order_id="ORD-2", artifact_id="ART-1")),
                       dict(business_refs=dict(order_id="ORD-1", artifact_id="ART-other")),
                       dict(business_reference_source="UNKNOWN")):
            with self.subTest(change=change), self.assertRaises(Error):
                remote.receipt_id(dict(tx, **change), "ART-1")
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

    def test_generic_attachments_keep_format_and_size_limits(self):
        info = storage.inspect_bytes('notes.txt', b'notes', 'attachment')
        self.assertEqual(info['size_bytes'], 5)
        info = storage.inspect_bytes('other.csv', b'name,value\na,10\n', 'attachment')
        self.assertEqual(info['precheck'], {'rows': 1, 'sales_table': False})
        for name, raw in [('x.exe', b'code'), ('../notes.txt', b'notes'),
                          ('notes.txt', b''), ('notes.txt', b'x' * (storage.MAX_BYTES + 1)),
                          ('bad.xlsx', b'not a workbook')]:
            with self.subTest(name=name), self.assertRaises(Error):
                storage.inspect_bytes(name, raw, 'attachment')

    def test_storage(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, STORAGE_DIR=tmp):
            key = storage.store(b"ok")
            self.assertEqual(storage.read(key, storage.hashlib.sha256(b"ok").hexdigest()), b"ok")
            Path(tmp, key).write_bytes(b"bad")
            for k in (key, "../secret"):
                with self.assertRaises(Error):
                    storage.read(k, storage.hashlib.sha256(b"ok").hexdigest())

    @unittest.skipUnless(os.name == "posix", "仅适用于 POSIX 权限")
    def test_private_storage_even_with_permissive_umask(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "uploads")
            with patch.dict(os.environ, STORAGE_DIR=str(root)):
                previous = os.umask(0)
                try:
                    key = storage.store(b"private")
                finally:
                    os.umask(previous)
                self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE((root / key).stat().st_mode), 0o600)

    @unittest.skipUnless(os.name == "posix", "仅适用于 POSIX 权限")
    def test_refuse_shared_storage_without_changing_its_permissions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, STORAGE_DIR=tmp):
            root = Path(tmp)
            key = storage.store(b"ok")
            for mode in (0o755, 0o710, 0o701):
                with self.subTest(mode=oct(mode)):
                    root.chmod(mode)
                    with self.assertRaises(Error) as denied:
                        storage.store(b"private")
                    self.assertEqual(denied.exception.status, 503)
                    with self.assertRaises(Error):
                        storage.read(key, storage.hashlib.sha256(b"ok").hexdigest())
                    self.assertEqual(stat.S_IMODE(root.stat().st_mode), mode)
                    self.assertEqual(list(root.iterdir()), [root / key])

    def test_storage_never_overwrites_an_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, STORAGE_DIR=tmp):
            key = storage.store(b"original")
            with patch.object(storage, "uuid4", return_value=Mock(hex=key)):
                with self.assertRaises(FileExistsError):
                    storage.store(b"replacement")
            self.assertEqual(Path(tmp, key).read_bytes(), b"original")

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

    def test_gateway_idempotency_key(self):
        for key in ("1", "org2.A_1-2", "a" * 128):
            self.assertEqual(remote.gateway_key(key), key)
        for key in ("", "order:1", "_key", "a" * 129, "x y", "x\n"):
            with self.subTest(key=key), self.assertRaises(Error):
                remote.gateway_key(key)

    def test_invalid_receipt_and_business_conflict(self):
        receipt = dict(business_id="ORD-1", tx_id="a"*64, validation_status="INVALID")
        with patch.dict(os.environ, BLOCKCHAIN_GATEWAY_TOKEN="a"*40,
                        BLOCKCHAIN_GATEWAY_URL="http://localhost:3000"), \
                patch.object(remote.http.client, "HTTPConnection") as client:
            conn = client.return_value
            response = conn.getresponse.return_value
            response.status = 409
            response.read.return_value = json.dumps(dict(code=4009, data=receipt)).encode()
            for _ in range(2):
                self.assertEqual(remote.call(remote.GATEWAY, "/orders", body={}, key="Key.1"), receipt)
                self.assertEqual(conn.request.call_args.args[3]["Idempotency-Key"], "Key.1")
            for raw in (b"conflict", b'{"code":4009}', b'{"code":4009,"data":{}}',
                        json.dumps(dict(code=409, data=receipt)).encode(),
                        json.dumps(dict(code=4009, data=dict(receipt, tx_id="bad"))).encode(),
                        json.dumps(dict(code=4009, data=dict(receipt, validation_status="VALID"))).encode()):
                response.read.return_value = raw
                with self.assertRaises(Error) as failure:
                    remote.call(remote.GATEWAY, "/orders", body={}, key="k")
                self.assertEqual(failure.exception.status, 409)

    def test_original_transaction_is_queried_as_submitter(self):
        original = dict(recovery_status="CONFIRMED", original_tx_id="a"*64, business_id="ORD-1",
                        validation_status="VALID", block_number="42", automatic_resubmit_allowed=False)
        replay = dict(tx_id="b"*64, validation_status="VALID", original_receipt=original)
        valid = dict(tx_id="a"*64, validation_status="VALID", block_number="42")
        with patch.object(remote, "call", side_effect=[replay, valid]) as send:
            tx = remote.business_transaction(replay["tx_id"], "ORD-1", "CreateOrderAndEscrow", "USR-1")
            self.assertEqual(tx["tx_id"], original["original_tx_id"])
            self.assertEqual(tx["block_number"], 42)
            send.assert_called_with(remote.GATEWAY, "/transactions/" + "a"*64, user="USR-1")
        with patch.object(remote, "call", return_value=dict(replay, business_id="ORD-1")):
            with self.assertRaises(Error):
                remote.verify_tx(replay["tx_id"])
        for change in (dict(recovery_status="UNCONFIRMED"), dict(recovery_status="INCONSISTENT"),
                       dict(business_id="ORD-2"), dict(automatic_resubmit_allowed=True),
                       dict(block_number=str(2**63)), dict(validation_status="UNKNOWN")):
            with self.subTest(change=change), self.assertRaises(Error):
                remote.receipt_id(dict(replay, original_receipt=dict(original, **change)), "ORD-1")

    def test_unrelated_price_change_is_never_claimed(self):
        actor = Mock(user_id="USR-3", org_id="ORG-002")
        payload = dict(agent_id="AGT-1", price=10, org_id=actor.org_id)
        with patch.object(remote, "call") as send:
            result = remote.RegistryAdapter().lookup(actor, "key", "UpdateAgentPrice", payload, None)
            self.assertEqual(result.status, "UNKNOWN")
            send.assert_not_called()

    def test_known_price_transaction_checks_current_asset(self):
        actor = Mock(user_id="USR-3", org_id="ORG-002")
        payload = dict(agent_id="AGT-1", price=10, org_id=actor.org_id)
        tx = dict(validation_status="VALID", tx_id="TX-1", business_id="AGT-1",
                  tx_type="UpdateAgentPrice", block_number="12")
        with patch.object(remote, "call", side_effect=[tx, payload]):
            result = remote.RegistryAdapter().lookup(actor, "key", "UpdateAgentPrice", payload, "TX-1")
            self.assertEqual((result.status, result.block_number), ("VALID", 12))
        with patch.object(remote, "call", side_effect=[tx, dict(payload, price_tx_id="TX-2")]):
            with self.assertRaises(Error):
                remote.RegistryAdapter().lookup(actor, "key", "UpdateAgentPrice", payload, "TX-1")
