import io
import json
import unittest
from unittest.mock import patch

from ai.org2_agents.transport import Pending, Transport


class Opener:
    def __init__(self):
        self.calls = []
        self.response = {"code": 0, "data": {"file_id": "FIL-output"}}

    def open(self, request, timeout):
        self.calls.append(request)
        return io.BytesIO(json.dumps(self.response).encode())


class TransportTests(unittest.TestCase):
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
