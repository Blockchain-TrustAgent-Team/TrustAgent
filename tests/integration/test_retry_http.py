"""真实 HTTP 调度与 Org2 计算。网关仅为临时测试边界，不代表 Fabric 实验。"""
import asyncio
import copy
import json

from fastapi.testclient import TestClient

from ai.orchestrator.clients import Services
from ai.orchestrator.engine import Engine
from ai.orchestrator.models import ExecuteRequest
from ai.orchestrator.planner import Planner
from ai.orchestrator.protocol import snapshot
from ai.orchestrator.store import Store
from ai.org2_agents.main import create_app
from ai.org2_agents.service import Service
from ai.org2_agents.store import Store as Org2Store
from backend.app.integrations import access
from tests.integration.test_ai_group import Boundary, InProcessServices, Org2Boundary
from tests.orchestrator.test_http_recovery import http_server


def test_retry_after_http_404_keeps_identity_and_reaches_second_failure(tmp_path, monkeypatch):
    monkeypatch.setenv('FILE_GRANT_SECRET', 'test-file-secret-' * 4)
    monkeypatch.setenv('ORG2_SERVICE_TOKEN', 'test-caller')
    boundary = Boundary('csv')  # 原样例有重复行，只统计会真实抛出 DataError。
    failures = {}
    original_get = boundary.get

    def get(path):
        if '/failures/' in path:
            return copy.deepcopy(failures[path])  # 与真实网关一致：没有 validation_status。
        return original_get(path)

    def post(path, body, key):
        assert path.endswith('/failure')
        identity = f"/orders/{boundary.order_id}/failures/{body['round']}/{body['subtask_id']}/{body['attempt']}"
        if identity not in failures:
            failures[identity] = dict(body, order_id=boundary.order_id, tx_id='test-failure-' + str(body['attempt']))
        if body['attempt'] == 2:
            boundary.order.update(status='REFUNDED', escrow_amount=0, refund_reason='EXECUTION_FAILED',
                                  refund_tx_id=failures[identity]['tx_id'])
        return dict(failures[identity])

    boundary.get, boundary.post = get, post
    agents = {'AGT-test-analysis':dict(agent_id='AGT-test-analysis', name='DataPro', org_id='ORG-002',
              capabilities=['data_analysis'], price=200, supported_inputs=['csv','xlsx'])}
    org2 = Service(Org2Store(tmp_path / 'org2.sqlite3'), Org2Boundary(boundary), agents)
    posts, missing = [], []

    with TestClient(create_app(org2, 'test-caller')) as client:
        def respond(method, path, headers, raw):
            if method == 'POST' and path.endswith('/execute'):
                body = json.loads(raw)
                posts.append((body, headers.get('Idempotency-Key')))
                if body['attempt'] == 2 and len([p for p in posts if p[0]['attempt'] == 2]) == 1:
                    return 503, {'code':9001,'data':None}  # 请求尚未交给 Org2。
            response = client.request(method, path, headers=headers, content=raw or None)
            if response.status_code == 404:
                missing.append(path)
            return response.status_code, response.json()

        with http_server(respond) as url:
            monkeypatch.setenv('ORG2_AGENTS_URL', url)

            class NetworkServices(InProcessServices):
                def __init__(self):
                    Services.__init__(self)
                    self.boundary = boundary

                async def call(self, service, method, path, body=None, key=None):
                    if service == 'org2':
                        return await Services.call(self, service, method, path, body, key)
                    if service == 'org3':
                        return {'items':[], 'next_cursor':None}
                    return await super().call(service, method, path, body, key)

            services = NetworkServices()
            plan = asyncio.run(Planner(services).generate(dict(task_id=boundary.task, plan_id=boundary.plan,
                task_revision=1, description='仅统计销售额', requirements=['交付地区销售额'],
                input_files=[boundary.original])))
            boundary.order = dict(snapshot(plan), order_id=boundary.order_id, status='ESCROWED',
                                  escrow_tx_id='test-escrow', escrow_amount=200)
            locked = {k:plan[k] for k in ('task_id','plan_id','task_revision','description','requirements',
                                         'input_files','subtasks','plan_hash','total_amount')}
            request = ExecuteRequest(execution_id='EXE-test-root', task_id=boundary.task, plan_id=boundary.plan,
                order_id=boundary.order_id, round=1, escrow_tx_id='test-escrow', plan=locked,
                input_files=[boundary.original])
            store = Store(tmp_path / 'orchestrator.sqlite3')
            try:
                engine = Engine(store, services)
                engine.create(request, 'test-start')
                first = asyncio.run(engine.run(request.execution_id))
                assert first['status'] == 'RUNNING'
                assert [c['attempt'] for c in first['children']] == [1,2]
                second_id = first['children'][1]['execution_id']
                assert org2.store.get(second_id) is None
                # 重启调度器：真实 HTTP 404 经传输层，按原编号、原幂等键补发。
                result = asyncio.run(Engine(store, services).run(request.execution_id))
                assert result['status'] == 'FAILED', result
                assert [c['attempt'] for c in result['children']] == [1,2]
                assert all(c['status'] == 'FAILED' for c in result['children'])
                assert '/api/v1/executions/' + second_id in missing
                retries = [p for p in posts if p[0]['attempt'] == 2]
                assert len(retries) == 2
                assert retries[0][1] == retries[1][1] == second_id
                assert [{k:v for k,v in body.items() if k!='file_token'} for body,key in retries][0] == {
                    k:v for k,v in retries[1][0].items() if k!='file_token'}
                assert org2.store.get(second_id)['error_code'] == 'INVALID_SALES_DATA'
                assert boundary.order['status'] == 'REFUNDED' and boundary.order['escrow_amount'] == 0
                assert len(failures) == 2
                assert not boundary.uploads
                # 再轮询不再生成第三次执行或重复失败提交。
                assert asyncio.run(engine.run(request.execution_id))['status'] == 'FAILED'
                assert len(posts) == 3 and len(failures) == 2
                assert 'file_token' not in json.dumps(store.all('execution'))
            finally:
                store.close()
