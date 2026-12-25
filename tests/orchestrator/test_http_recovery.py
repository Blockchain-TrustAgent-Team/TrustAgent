"""真实本机 HTTP 传输回归；服务响应为测试数据，不调用 Fabric。"""
import asyncio
import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from ai.orchestrator.clients import Services
from ai.orchestrator.protocol import Error
from shared.llm import ModelError


@contextmanager
def http_server(respond):
    class Handler(BaseHTTPRequestHandler):
        def handle_request(self):
            raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
            status, body = respond(self.command, self.path, dict(self.headers), raw)
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = handle_request

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize('status', [401, 403, 404, 409, 422, 429, 500, 503])
def test_real_http_status_survives_adapter(monkeypatch, status):
    with http_server(lambda *args: (status, {'detail':'private-response-body'})) as url:
        monkeypatch.setenv('ORG2_AGENTS_URL', url)
        monkeypatch.setenv('ORG2_SERVICE_TOKEN', 'test-token')
        with pytest.raises(Error) as caught:
            asyncio.run(Services().call('org2', 'GET', '/executions/EXE-missing'))
    assert caught.value.status == (503 if status >= 500 else status)
    assert 'private-response-body' not in str(caught.value)


@pytest.mark.parametrize('response', [b'invalid-json', {'code':0}, {'code':3003,'data':{}},
                                     {'code':0,'data':None}, {'code':False,'data':{}}])
def test_bad_responses_are_not_absence(monkeypatch, response):
    with http_server(lambda *args: (200, response)) as url:
        monkeypatch.setenv('ORG2_AGENTS_URL', url)
        monkeypatch.setenv('ORG2_SERVICE_TOKEN', 'test-token')
        with pytest.raises(Error) as caught:
            asyncio.run(Services().call('org2', 'GET', '/executions/EXE-test'))
    assert caught.value.status == 503


def test_unknown_transport_error_is_not_absence(monkeypatch):
    def timeout(*args, **kwargs):
        raise ModelError('服务超时、不可达或返回非法 JSON')
    monkeypatch.setenv('ORG2_SERVICE_TOKEN', 'test-token')
    monkeypatch.setattr('ai.orchestrator.clients.json_request', timeout)
    with pytest.raises(Error) as caught:
        asyncio.run(Services().call('org2', 'GET', '/executions/EXE-test'))
    assert caught.value.status == 503
