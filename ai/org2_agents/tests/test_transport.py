import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from ai.org2_agents.transport import NotSubmitted, Pending, Transport


class Opener:
    def __init__(self):
        self.calls = []
        self.response = {"code": 0, "data": {"file_id": "FIL-output"}}

    def open(self, request, timeout):
        self.calls.append(request)
        return io.BytesIO(json.dumps(self.response).encode())


class TransportTests(unittest.TestCase):
    def test_gateway_key_validation_happens_before_network(self):
        transport = Transport()
        transport.gateway_token = "gateway-test"
        transport.opener = Opener()
        for key in (None, "", "EXE-1:evidence:analysis", "-bad", "a b", "a\n", "中", "a" * 129):
            with self.subTest(key=key), self.assertRaises(NotSubmitted):
                transport.post("gateway", "/orders/ORD-1/evidence", {}, key)
        self.assertFalse(transport.opener.calls)
        for key in ("a", "a" * 128, "EXE-1-evidence-cleaned_table", "EXE_1.failure"):
            transport.post("gateway", "/orders/ORD-1/evidence", {}, key)
        for request in transport.opener.calls:
            self.assertEqual(len([k for k, _ in request.header_items() if k.lower() == "idempotency-key"]), 1)

    def test_missing_gateway_credential_is_definitely_not_submitted(self):
        transport = Transport()
        transport.gateway_token = ""
        transport.opener = Opener()
        with self.assertRaises(NotSubmitted):
            transport.post("gateway", "/orders/ORD-1/failure", {}, "EXE-1-failure")
        self.assertFalse(transport.opener.calls)

    def test_retry_keeps_key_and_uses_independent_request_id(self):
        transport = Transport()
        transport.gateway_token = "gateway-test"
        transport.opener = Opener()
        for _ in range(2):
            transport.post("gateway", "/orders/ORD-1/failure", {}, "EXE-1-failure")
        one, two = transport.opener.calls
        self.assertEqual(one.get_header("Idempotency-key"), two.get_header("Idempotency-key"))
        self.assertNotEqual(one.get_header("X-request-id"), two.get_header("X-request-id"))
        self.assertNotEqual(one.get_header("Idempotency-key"), one.get_header("X-request-id"))

    def test_network_and_http_errors_cannot_prove_no_submission(self):
        transport = Transport()
        transport.gateway_token = "gateway-test"
        for error in (TimeoutError(), URLError("sensitive-detail"),
                      HTTPError("http://test", 404, "sensitive-detail", {}, io.BytesIO()),
                      HTTPError("http://test", 400, "sensitive-detail", {},
                                io.BytesIO(b'{"code":4000,"data":null}'))):
            with self.subTest(error=type(error).__name__):
                with patch.object(transport.opener, "open", side_effect=error):
                    with self.assertRaises(Pending) as caught:
                        transport.post("gateway", "/orders/ORD-1/failure", {}, "EXE-1-failure")
                self.assertNotIsInstance(caught.exception, NotSubmitted)
                self.assertNotIn("sensitive-detail", str(caught.exception))

    def test_child_grant_is_scoped_and_does_not_replace_gateway_identity(self):
        with patch.dict("os.environ", {"ORG2_BACKEND_TOKEN": "backend-test", "ORG2_GATEWAY_TOKEN": "gateway-test"}):
            transport = Transport()
        transport.opener = Opener()
        with transport.file_grant("child-test"):
            transport.get("backend", "/files/FIL-1")
            transport.get("gateway", "/orders/ORD-1")
        transport.get("backend", "/files/FIL-1")
        self.assertEqual([r.get_header("Authorization") for r in transport.opener.calls],
                         ["Bearer child-test", "Bearer gateway-test", "Bearer backend-test"])
        self.assertIsNone(transport.grant.get())
        with self.assertRaises(Pending):
            with transport.file_grant("child-test"):
                raise Pending("模拟工作线程中断")
        self.assertIsNone(transport.grant.get())

    def test_isolated_credentials_and_upload_fields(self):
        with patch.dict("os.environ", {"ORG2_BACKEND_TOKEN": "backend-test", "ORG2_GATEWAY_TOKEN": "gateway-test"}):
            transport = Transport()
        opener = Opener()
        transport.opener = opener
        transport.get("gateway", "/orders/ORD-1")
        transport.upload(b"example csv bytes", "cleaned.csv", {"task_id": "TSK-1", "execution_id": "EXE-1", "kind": "cleaned_table", "version": 2, "artifact_id": "ART-original"}, "upload-key")
        self.assertEqual(opener.calls[0].get_header("Authorization"), "Bearer gateway-test")
        upload = opener.calls[1]
        self.assertEqual(upload.get_header("Authorization"), "Bearer backend-test")
        self.assertEqual(upload.get_header("Idempotency-key"), "upload-key")
        self.assertIn(b'name="artifact_id"\r\n\r\nART-original', upload.data)
        self.assertIn(b"example csv bytes", upload.data)

    def test_missing_credentials_and_malformed_envelope_are_pending(self):
        with patch.dict("os.environ", {"ORG2_BACKEND_TOKEN": "", "ORG2_GATEWAY_TOKEN": ""}):
            transport = Transport()
        with self.assertRaises(Pending):
            transport.get("gateway", "/orders/ORD-1")
        transport.backend_token = "test"
        transport.opener = Opener()
        transport.opener.response = {"code": 1, "data": None}
        with self.assertRaises(Pending):
            transport.get("backend", "/files/FIL-1")


if __name__ == "__main__":
    unittest.main()
