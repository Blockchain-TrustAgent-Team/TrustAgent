"""使用临时日志和测试网关验证提交恢复；不发送真实交易。"""

import copy
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai.org2_agents.audit_submissions import inspect
from ai.org2_agents.service import BINDING_DEFINITIONS, Service, digest, public_job
from ai.org2_agents.store import Store
from ai.org2_agents.transport import NotSubmitted, Pending
from ai.org2_agents.tests.test_service import AGENTS, REQUEST, FakeTransport


class StrictGateway(FakeTransport):
    def post(self, service, path, body, key):
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", key), key
        return super().post(service, path, body, key)


class GatewayRecoveryTests(unittest.TestCase):
    def test_metadata_lookup_checks_transaction_without_resubmitting(self):
        self.setup_job()
        self.transport.evidence_status = "PENDING"
        self.service.run("EXE-002")
        self.assertEqual(len(self.transport.posts), 1)
        get = self.transport.get
        def lookup(service, path):
            value = get(service, path)
            if "/evidence/" in path:
                value.pop("validation_status", None)
            return value
        with patch.object(self.transport, "get", side_effect=lookup):
            self.transport.tx_status = "UNKNOWN"
            self.service.run("EXE-002")
            self.assertEqual(len(self.transport.posts), 1)
            self.assertEqual(self.store.get("EXE-002")["status"], "RUNNING")
            self.transport.tx_status = "VALID"
            self.transport.evidence_status = "VALID"
            self.restart()
            self.service.run("EXE-002")
        self.assertEqual(self.store.get("EXE-002")["status"], "COMPLETED")
        self.assertEqual(len(self.transport.posts), 2)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "jobs.sqlite3"

    def tearDown(self):
        self.directory.cleanup()

    def setup_job(self, failure=False, execution_id="EXE-002"):
        self.store = Store(self.path)
        self.transport = StrictGateway()
        self.service = Service(self.store, self.transport, AGENTS)
        if failure:
            self.transport.content = b"bad,header\n"
            self.transport.order["input_hashes"] = [digest(self.transport.content)]
        self.service.accept("AGT-001", {**REQUEST, "execution_id": execution_id}, "run-key")

    def restart(self):
        self.service = Service(Store(self.path), self.transport, AGENTS)

    def prepare_legacy(self, failure):
        self.setup_job(failure)
        with patch.object(self.transport, "post", side_effect=Pending("旧版响应未决")):
            self.service.run("EXE-002")
        job = self.store.get("EXE-002")
        if failure:
            job.pop("failure_key")
        else:
            job["outputs"][0].pop("submission_key")
        self.store.save(job)
        return job

    def test_gateway_keys_and_replay_at_maximum_execution_id_length(self):
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                self.path = Path(directory) / "jobs.sqlite3"
                eid = "E" * 64
                self.setup_job(failure, eid)
                self.service.run(eid)
                expected = [eid + "-failure"] if failure else [
                    eid + "-evidence-cleaned_table", eid + "-evidence-change_log"]
                self.assertEqual([p[2] for p in self.transport.posts], expected)
                before = len(self.transport.posts)
                self.restart()
                self.service.run(eid)
                self.assertEqual(len(self.transport.posts), before)
                self.assertNotIn("submission_key", str(public_job(self.store.get(eid))))

    def test_local_rejection_retries_with_same_key_after_restart(self):
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                self.path = Path(directory) / "jobs.sqlite3"
                self.setup_job(failure)
                with patch.object(self.transport, "post", side_effect=NotSubmitted("未配置凭证")) as post:
                    self.service.run("EXE-002")
                    key = post.call_args.args[-1]
                job = self.store.get("EXE-002")
                state = job if failure else job["outputs"][0]
                self.assertFalse(state["failure_submitted" if failure else "submitted"])
                self.assertEqual(state["failure_key" if failure else "submission_key"], key)
                self.restart()
                self.service.run("EXE-002")
                self.assertEqual(self.transport.posts[0][2], key)
                self.assertEqual(self.store.get("EXE-002")["status"], "FAILED" if failure else "COMPLETED")

    def test_unknown_submission_and_missing_record_never_resubmit(self):
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                self.path = Path(directory) / "jobs.sqlite3"
                self.setup_job(failure)
                with patch.object(self.transport, "post", side_effect=Pending("响应丢失")) as post:
                    self.service.run("EXE-002")
                    self.assertEqual(post.call_count, 1)
                self.restart()
                original_get = self.transport.get
                def missing(service, path):
                    if "/evidence/" in path or "/failures/" in path:
                        raise Pending("404 或尚未可见")
                    return original_get(service, path)
                with patch.object(self.transport, "get", side_effect=missing):
                    self.service.run("EXE-002")
                    self.service.run("EXE-002")
                job = self.store.get("EXE-002")
                self.assertEqual(job["status"], "RUNNING")
                self.assertTrue(job["failure_submitted"] if failure else job["outputs"][0]["submitted"])
                self.assertFalse(self.transport.posts)

    def test_only_valid_transactions_finish_evidence_or_failure(self):
        for failure in (False, True):
            for status in ("PENDING", "UNKNOWN", "INVALID"):
                with self.subTest(failure=failure, status=status), tempfile.TemporaryDirectory() as directory:
                    self.path = Path(directory) / "jobs.sqlite3"
                    self.setup_job(failure)
                    self.transport.evidence_status = status
                    self.service.run("EXE-002")
                    self.restart()
                    self.service.run("EXE-002")
                    job = self.store.get("EXE-002")
                    self.assertEqual(job["status"], "RUNNING")
                    self.assertEqual(len(self.transport.posts), 1)
                    self.assertEqual(public_job(job)["outputs"], [])
                    self.transport.evidence_status = "VALID"
                    if failure:
                        self.transport.failure["validation_status"] = "VALID"
                    self.service.run("EXE-002")
                    self.assertEqual(self.store.get("EXE-002")["status"], "FAILED" if failure else "COMPLETED")

    def test_legacy_submitted_record_only_queries_and_resumes_valid_match(self):
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                self.path = Path(directory) / "jobs.sqlite3"
                job = self.prepare_legacy(failure)
                r = job["request"]
                if failure:
                    expected = {k: r[k] for k in ("round", "subtask_id", "attempt", "execution_id")}
                else:
                    output = job["outputs"][0]
                    expected = {k: output[k] for k in ("artifact_id", "version", "sha256", "kind")}
                    expected.update(round=r["round"], subtask_id=r["subtask_id"], agent_id=job["agent_id"])
                result = {**expected, "tx_id": "test-legacy-tx", "validation_status": "VALID"}
                if failure:
                    self.transport.failure = result
                else:
                    self.transport.evidence[output["artifact_id"] + "/1"] = result
                self.restart()
                self.service.run("EXE-002")
                self.assertEqual(self.store.get("EXE-002")["status"], "FAILED" if failure else "COMPLETED")
                # 清洗的第二个成果尚未提交，允许它按新规则首次提交。
                self.assertEqual(len(self.transport.posts), 0 if failure else 1)
                if not failure:
                    self.assertEqual(self.transport.posts[0][1]["kind"], "change_log")

    def test_legacy_missing_or_mismatched_record_keeps_unknown(self):
        for failure in (False, True):
            for result in (None, {"validation_status": "VALID", "tx_id": "test-other-tx"}):
                with self.subTest(failure=failure, result=result), tempfile.TemporaryDirectory() as directory:
                    self.path = Path(directory) / "jobs.sqlite3"
                    self.prepare_legacy(failure)
                    self.restart()
                    original_get = self.transport.get
                    def lookup(service, path):
                        if "/evidence/" in path or "/failures/" in path:
                            if result is None:
                                raise Pending("记录未找到")
                            return copy.deepcopy(result)
                        return original_get(service, path)
                    with patch.object(self.transport, "get", side_effect=lookup):
                        self.service.run("EXE-002")
                    self.assertFalse(self.transport.posts)
                    self.assertEqual(self.store.get("EXE-002")["status"], "RUNNING")

    def test_catalog_formats_match_cleaning_and_analysis_deliveries(self):
        self.assertEqual(BINDING_DEFINITIONS["org2-cleaning"]["supported_inputs"], ["csv", "xlsx"])
        self.assertEqual(BINDING_DEFINITIONS["org2-analysis"]["supported_inputs"], ["csv", "xlsx"])
        self.assertEqual(BINDING_DEFINITIONS["org2-cleaning"]["supported_outputs"], ["csv", "json"])
        self.assertEqual(BINDING_DEFINITIONS["org2-analysis"]["supported_outputs"], ["json"])

    def test_audit_does_not_create_database(self):
        self.assertEqual(inspect(self.path), {"database_exists": False, "pending_operations": []})
        self.assertFalse(self.path.exists())

    def test_audit_classifies_legacy_without_mutation_or_secrets(self):
        job = self.prepare_legacy(False)
        job["request"]["file_token"] = "test-secret-must-not-be-printed"
        self.store.save(job)
        before = self.path.read_bytes()
        report = inspect(self.path)
        self.assertEqual([o["submission_state"] for o in report["pending_operations"]],
                         ["UNKNOWN_LEGACY", "NOT_SUBMITTED"])
        self.assertNotIn("test-secret", str(report))
        self.assertEqual(self.path.read_bytes(), before)
