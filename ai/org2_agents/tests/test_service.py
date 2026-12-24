"""外部响应仅用于测试，不导入正式服务运行路径。"""

import copy
import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from ai.org2_agents.main import create_app
from ai.org2_agents.sales import cleaned_csv, clean, read_table
from ai.org2_agents.service import Rejected, Service, digest
from ai.org2_agents.store import Conflict, Store
from ai.org2_agents.transport import Pending
from shared.config import ROOT
from shared.agent_bindings import BindingError

AGENTS = {"AGT-001": {"agent_id": "AGT-001", "name": "CleanBot", "org_id": "ORG-002", "capabilities": ["data_cleaning"], "price": 100},
          "AGT-002": {"agent_id": "AGT-002", "name": "DataPro", "org_id": "ORG-002", "capabilities": ["data_analysis"], "price": 200}}
REQUEST = {"task_id": "TSK-001", "plan_id": "PLN-001", "order_id": "ORD-001", "subtask_id": "SUB-001",
           "execution_id": "EXE-002", "parent_execution_id": "EXE-001", "input_files": ["FIL-001"],
           "requirements": ["保留清洗记录"], "round": 1, "attempt": 1}


class FakeTransport:
    def __init__(self):
        self.content = (ROOT / "datasets" / "sales" / "sales.csv").read_bytes()
        self.order = {"task_id": "TSK-001", "plan_id": "PLN-001", "order_id": "ORD-001", "status": "ESCROWED",
                      "escrow_tx_id": "test-escrow", "input_hashes": [digest(self.content)],
                      "items": [{"subtask_id": "SUB-001", "agent_id": "AGT-001", "org_id": "ORG-002", "capability": "data_cleaning", "dependencies": []}]}
        self.tx_status = "VALID"
        self.evidence_status = "VALID"
        self.uploads, self.posts, self.evidence = {}, [], {}
        self.failure = None
        self.metadata = {}
        self.artifacts = []
        self.unknown_after_submit = False
        self.upload_response_lost = False

    def get(self, service, path):
        if path.startswith("/transactions/"):
            return {"tx_id":path.rsplit("/",1)[1], "validation_status": self.tx_status}
        if "/evidence/" in path:
            result = copy.deepcopy(self.evidence[path.split("/evidence/")[1]])
            result["validation_status"] = self.evidence_status
            return result
        if "/failures/" in path:
            if self.failure is None:
                raise Pending("失败记录未决")
            return self.failure
        if path.endswith("/artifacts"):
            return {"items": self.artifacts}
        return copy.deepcopy(self.order)

    def download(self, file_id):
        return {"filename": "sales.csv", "task_id": "TSK-001", "sha256": digest(self.content), **self.metadata}, self.content

    def upload(self, content, filename, fields, key):
        if key not in self.uploads:
            number = len(self.uploads) + 1
            self.uploads[key] = (content, copy.deepcopy(fields), {"file_id": f"FIL-out-{number}", "artifact_id": fields.get("artifact_id", f"ART-{number}"), "sha256": digest(content)})
        if self.upload_response_lost:
            self.upload_response_lost = False
            raise Pending("上传响应丢失")
        return copy.deepcopy(self.uploads[key][2])

    def post(self, service, path, body, key):
        self.posts.append((path, copy.deepcopy(body), key))
        result = {**body, "tx_id": "test-transaction-" + str(len(self.posts)), "validation_status": self.evidence_status}
        if path.endswith("/failure"):
            self.failure = result
        else:
            self.evidence[body["artifact_id"] + "/" + str(body["version"])] = result
        if self.unknown_after_submit:
            self.unknown_after_submit = False
            raise Pending("交易提交后响应丢失")
        return result


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.directory.name) / "jobs.sqlite3")
        self.transport = FakeTransport()
        self.service = Service(self.store, self.transport, AGENTS)

    def tearDown(self):
        self.directory.cleanup()

    def submit(self, request=None):
        return self.service.accept("AGT-001", request or REQUEST, "run-key")

    def test_complete_real_files_and_replay(self):
        self.submit()
        self.service.run("EXE-002")
        job = self.store.get("EXE-002")
        self.assertEqual(job["status"], "COMPLETED")
        self.assertEqual(job["metrics"]["valid_rows"], 4)
        self.assertEqual(len(job["outputs"]), 2)
        self.assertEqual(len(self.transport.posts), 2)
        self.transport.order["status"] = "SETTLED"
        replay, created = self.submit()
        self.assertFalse(created)
        self.service.run("EXE-002")
        self.assertEqual(len(self.transport.posts), 2)
        self.assertEqual(replay["status"], "COMPLETED")

    def test_conflicting_keys_ids_and_attempt_slots(self):
        self.submit()
        for request, key in (({**REQUEST, "requirements": ["不同"]}, "run-key"),
                             ({**REQUEST, "execution_id": "EXE-003"}, "another-key"), (REQUEST, "another-key")):
            with self.subTest(request=request, key=key), self.assertRaises(Conflict):
                self.service.accept("AGT-001", request, key)

    def test_unknown_escrow_does_not_execute(self):
        self.transport.tx_status = "UNKNOWN"
        with self.assertRaises(Pending):
            self.submit()
        self.assertIsNone(self.store.get("EXE-002"))
        self.assertFalse(self.transport.uploads)

    def test_wrong_order_or_unpurchased_service_rejected(self):
        for change in ({"task_id": "OTHER"}, {"status": "REFUNDED"}, {"status": "REVISING"}, {"items": []}):
            original = copy.deepcopy(self.transport.order)
            self.transport.order.update(change)
            with self.subTest(change=change), self.assertRaises(Rejected):
                self.submit()
            self.transport.order = original

    def test_unknown_evidence_recovers_after_restart_without_second_write(self):
        self.transport.unknown_after_submit = True
        self.submit()
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "RUNNING")
        restarted = Service(Store(Path(self.directory.name) / "jobs.sqlite3"), self.transport, AGENTS)
        restarted.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "COMPLETED")
        self.assertEqual(len(self.transport.posts), 2)
        self.assertEqual(len(self.transport.uploads), 2)

    def test_upload_lost_response_reuses_key(self):
        self.transport.upload_response_lost = True
        self.submit()
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "RUNNING")
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "COMPLETED")
        self.assertEqual(len(self.transport.uploads), 2)

    def test_committed_results_can_recover_after_order_settled(self):
        self.transport.evidence_status = "UNKNOWN"
        self.submit()
        self.service.run("EXE-002")
        # 先使第二个成果也已提交，再模拟订单进入终态及最后一次本地同步丢失。
        self.transport.evidence_status = "VALID"
        self.transport.unknown_after_submit = True
        self.service.run("EXE-002")
        self.assertEqual(len(self.transport.posts), 2)
        self.transport.order["status"] = "SETTLED"
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "COMPLETED")
        self.assertEqual(len(self.transport.posts), 2)

    def test_compute_failure_timeout_queries_without_another_write(self):
        self.transport.content = b"bad,header\n"
        self.transport.order["input_hashes"] = [digest(self.transport.content)]
        self.transport.unknown_after_submit = True
        self.submit()
        self.service.run("EXE-002")
        self.assertNotEqual(self.store.get("EXE-002")["status"], "FAILED")
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "FAILED")
        self.assertEqual(len(self.transport.posts), 1)

    def test_upstream_unavailable_does_not_count_failure(self):
        self.submit()
        def unavailable(file_id):
            raise Pending("文件服务离线")
        self.transport.download = unavailable
        self.service.run("EXE-002")
        job = self.store.get("EXE-002")
        self.assertEqual(job["status"], "RUNNING")
        self.assertNotIn("error_code", job)
        self.assertFalse(self.transport.posts)

    def test_invalid_file_failure_waits_for_valid_transaction(self):
        self.transport.content = b"bad,header\n"
        self.transport.order["input_hashes"] = [digest(self.transport.content)]
        self.transport.evidence_status = "UNKNOWN"
        self.submit()
        self.service.run("EXE-002")
        self.assertNotEqual(self.store.get("EXE-002")["status"], "FAILED")
        self.assertFalse(self.transport.uploads)
        self.transport.failure["validation_status"] = "VALID"
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "FAILED")
        self.assertEqual(len(self.transport.posts), 1)

    def test_input_scope_rejection_never_records_computational_failure(self):
        self.transport.metadata["task_id"] = "OTHER"
        self.submit()
        self.service.run("EXE-002")
        self.assertIn("pending_reason", self.store.get("EXE-002"))
        self.assertFalse(self.transport.posts)

    def test_retry_requires_valid_first_failure(self):
        request = {**REQUEST, "execution_id": "EXE-003", "attempt": 2}
        with self.assertRaises(Pending):
            self.submit(request)
        self.transport.failure = {"order_id":"ORD-001", "subtask_id":"SUB-001", "round":1,
                                  "attempt":1, "tx_id":"test-first-failure", "execution_id":"EXE-002"}
        self.submit(request)

    def test_retry_checks_first_failure_identity_and_transaction_separately(self):
        request = {**REQUEST, "execution_id":"EXE-003", "attempt":2}
        first = {"order_id":"ORD-001", "subtask_id":"SUB-001", "round":1,
                 "attempt":1, "tx_id":"test-first-failure", "execution_id":"EXE-002"}
        self.transport.failure = first
        original = self.transport.get
        for state in ("PENDING", "UNKNOWN", "INVALID"):
            def get(service, path):
                if path == "/transactions/test-first-failure":
                    return {"tx_id":"test-first-failure", "validation_status":state}
                return original(service, path)
            with patch.object(self.transport, "get", side_effect=get), self.assertRaises(Pending):
                self.submit(request)
            self.assertIsNone(self.store.get("EXE-003"))
        for field, value in (("order_id","ORD-other"), ("subtask_id","SUB-other"),
                             ("round",2), ("attempt",2), ("execution_id","EXE-003")):
            self.transport.failure = {**first, field:value}
            with self.assertRaises(Rejected):
                self.submit(request)
        self.transport.failure = first
        self.submit(request)

    def test_revision_preserves_artifact_ids_and_increments_versions(self):
        self.submit()
        self.service.run("EXE-002")
        first = self.store.get("EXE-002")
        first_ids = {o["artifact_id"] for o in first["outputs"]}
        self.transport.order["status"] = "REVISING"
        self.service = Service(Store(self.store.path), self.transport, AGENTS)
        original_get = self.transport.get
        def get(service, path):
            self.assertNotEqual(service, "backend", "重做不应依赖用户成果列表接口")
            return original_get(service, path)
        self.transport.get = get
        self.service.accept("AGT-001", {**REQUEST, "execution_id":"EXE-003", "round":2}, "revise-key")
        self.service.run("EXE-003")
        job = self.store.get("EXE-003")
        self.assertEqual(job["status"], "COMPLETED")
        self.assertEqual({x["version"] for x in job["outputs"]}, {2})
        self.assertEqual({x["artifact_id"] for x in job["outputs"]}, first_ids)

    def test_analysis_service_outputs_real_statistics(self):
        self.transport.content = cleaned_csv(clean(read_table(self.transport.content, "sales.csv"))[0])
        self.transport.order["input_hashes"] = [digest(self.transport.content)]
        self.transport.order["items"][0].update(agent_id="AGT-002", capability="data_analysis")
        self.service.accept("AGT-002", REQUEST, "analysis-key")
        self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "COMPLETED")
        generated = json.loads(next(iter(self.transport.uploads.values()))[0])
        self.assertEqual(generated["total_fen"], 45000)

    def test_http_auth_evaluation_idempotency_and_async_execution(self):
        with TestClient(create_app(self.service, "test-secret")) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/api/v1/agents").status_code, 401)
            headers = {"Authorization": "Bearer test-secret", "Idempotency-Key": "eval-key", "X-Request-ID": "REQ-test"}
            evaluate = {"task_id": "TSK-001", "subtask_id": "SUB-001", "required_capability": "data_cleaning", "input_format": "csv", "description": "清洗"}
            first = client.post("/api/v1/agents/AGT-001/evaluate", json=evaluate, headers=headers)
            self.assertTrue(first.json()["data"]["accepted"])
            self.assertEqual(first.json()["data"]["reason"], "")
            self.assertEqual(first.json()["request_id"], "REQ-test")
            changed = client.post("/api/v1/agents/AGT-001/evaluate", json={**evaluate, "input_format": "xls"}, headers=headers)
            self.assertEqual(changed.status_code, 409)
            headers["Idempotency-Key"] = "run-key"
            invalid = client.post("/api/v1/agents/AGT-001/execute", json={**REQUEST, "signer": "Org2"}, headers=headers)
            self.assertEqual(invalid.status_code, 422)
            invalid = client.post("/api/v1/agents/AGT-001/execute", json={**REQUEST, "round": True}, headers=headers)
            self.assertEqual(invalid.status_code, 422)
            submitted = client.post("/api/v1/agents/AGT-001/execute", json=REQUEST, headers=headers)
            self.assertEqual(submitted.status_code, 202)
            result = client.get("/api/v1/executions/EXE-002", headers=headers)
            self.assertEqual(result.json()["data"]["status"], "COMPLETED")
            self.assertEqual(len(result.json()["data"]["outputs"]), 2)
            replay = client.post("/api/v1/agents/AGT-001/evaluate", json=evaluate,
                                 headers={**headers, "Idempotency-Key": "eval-key"})
            self.assertEqual(replay.json()["data"], first.json()["data"])

    def test_default_app_starts_without_external_services(self):
        with patch.dict("os.environ", {"ORG2_STORAGE_DIR": self.directory.name}), patch(
                "shared.agent_bindings.load_bindings", side_effect=BindingError("offline")):
            with TestClient(create_app(caller_token="test-secret")) as client:
                self.assertEqual(client.get("/health").json()["status"], "ok")
                self.assertEqual(client.get("/openapi.json").status_code, 200)
                listing = client.get("/api/v1/agents", headers={"Authorization": "Bearer test-secret"})
                self.assertEqual(listing.status_code, 503)

    def test_child_grant_reaches_worker_but_is_not_persisted_or_fingerprinted(self):
        active, used = {}, []
        @contextmanager
        def file_grant(token):
            active["token"] = token
            try:
                yield
            finally:
                active.clear()
        download = self.transport.download
        def authorized_download(file_id):
            used.append(active.get("token"))
            return download(file_id)
        self.transport.file_grant = file_grant
        self.transport.download = authorized_download
        headers = {"Authorization": "Bearer test-secret", "Idempotency-Key": "run-key"}
        with TestClient(create_app(self.service, "test-secret")) as client:
            first = client.post("/api/v1/agents/AGT-001/execute",
                                json={**REQUEST, "file_token": "child-secret-one"}, headers=headers)
            self.assertEqual(first.status_code, 202)
            replay = client.post("/api/v1/agents/AGT-001/execute",
                                 json={**REQUEST, "file_token": "child-secret-two"}, headers=headers)
            self.assertEqual(replay.status_code, 200)
            self.assertEqual(replay.json()["data"]["status"], "COMPLETED")
            self.assertNotIn("child-secret", replay.text)
        self.assertEqual(used, ["child-secret-one"])
        self.assertEqual(active, {})
        self.assertNotIn("file_token", self.store.get("EXE-002")["request"])
        self.assertNotIn(b"child-secret", Path(self.store.path).read_bytes())


if __name__ == "__main__":
    unittest.main()
