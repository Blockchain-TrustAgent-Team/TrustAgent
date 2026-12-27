"""临时状态与测试服务验证终态收尾；不修改演示数据库或发送真实交易。"""
import asyncio
import copy

import pytest
from fastapi.testclient import TestClient

from ai.orchestrator.engine import Engine, needs_recovery
from ai.orchestrator.main import create_app
from ai.orchestrator.models import ReviseRequest
from ai.orchestrator.planner import Planner
from ai.orchestrator.protocol import Error
from tests.orchestrator.test_orchestrator import FakeServices, plan_request, run, state


class Services(FakeServices):
    async def call(self, service, method, path, body=None, key=None):
        result = await super().call(service, method, path, body, key)
        if service in ('org2','org3') and method == 'GET' and path.startswith('/executions/'):
            job = self.jobs[result['execution_id']]
            result.update({k:job[k] for k in ('execution_id','parent_execution_id','task_id','order_id',
                                             'plan_id','subtask_id','round','attempt')})
            agent = next(p[2].split('/')[2] for p in self.calls if p[1] == 'POST'
                         and p[2].endswith('/execute') and p[3]['execution_id'] == result['execution_id'])
            result['agent_id'] = agent
        return result


def completed(state, description='只清洗'):
    services = Services()
    body = services.bind(run(Planner(services).generate(plan_request(description))))
    engine = Engine(state, services)
    engine.create(body, 'start')
    result = run(engine.run(body.execution_id))
    assert result['status'] == 'COMPLETED'
    return services, result


@pytest.mark.parametrize('child_stale', [False, True])
@pytest.mark.parametrize('terminal', ['SETTLED','REFUNDED'])
def test_completed_order_recovers_stale_root_and_outputs(state, child_stale, terminal):
    services, root = completed(state)
    expected = copy.deepcopy(root['outputs'])
    services.order_body.update(status=terminal, escrow_amount=0, settlement_tx_id='TX-settle',
                               refund_tx_id='TX-refund', refund_reason='REVIEW_REJECTED')
    root.update(status='RUNNING', waiting_reason='订单当前不可执行', outputs=[])
    if child_stale:
        root['children'][0].update(status='RUNNING', outputs=[])
    state.put('execution', root['execution_id'], root)
    calls, events = len(services.calls), len(services.events)
    result = run(Engine(state, services).run(root['execution_id']))
    assert result['status'] == 'COMPLETED' and result['waiting_reason'] is None
    assert result['outputs'] == expected
    assert all(c['status'] == 'COMPLETED' for c in result['children'])
    assert not needs_recovery(result)
    assert not any(call[1] == 'POST' for call in services.calls[calls:])
    assert len(services.events) == events
    assert run(Engine(state, services).run(root['execution_id'])) == result


def refunded(state):
    services = Services()
    body = services.bind(run(Planner(services).generate(plan_request('清洗并统计'))))
    services.fail_cap, services.fail_attempts = 'data_analysis', {1,2}
    engine = Engine(state, services)
    engine.create(body, 'start')
    root = run(engine.run(body.execution_id))
    assert root['status'] == 'FAILED'
    services.order_body.update(status='REFUNDED', escrow_amount=0, refund_reason='EXECUTION_FAILED',
                               refund_tx_id=root['children'][-1]['failure_tx_id'])
    root['children'][-1].update(status='RUNNING', failure_tx_id=None)
    state.put('execution', root['execution_id'], root)
    return services, root


def test_tick_repairs_old_failed_root_and_preserves_completed_children(state):
    services, root = refunded(state)
    successful = copy.deepcopy(root['children'][0])
    calls, events = len(services.calls), len(services.events)
    app = create_app(store=state, services=services, token='test-token', background=False)
    with TestClient(app) as client:
        client.portal.call(app.state.tick)
        client.portal.call(app.state.tick)
    result = state.get('execution', root['execution_id'])
    assert result['status'] == 'FAILED' and result['waiting_reason'] is None
    assert result['children'][0] == successful
    assert [c['status'] for c in result['children']] == ['COMPLETED','FAILED','FAILED']
    assert result['children'][-1]['failure_tx_id'] == services.order_body['refund_tx_id']
    assert not needs_recovery(result)
    assert not any(c[1] == 'POST' for c in services.calls[calls:])
    assert len(services.events) == events


@pytest.mark.parametrize('status', [404,503])
def test_closed_order_never_resends_when_execution_query_is_unavailable(state, status):
    services, root = refunded(state)
    original = services.call
    def broken(service, method, path, body=None, key=None):
        if service == 'org2' and method == 'GET' and path.startswith('/executions/'):
            raise Error(status, '测试执行查询未决')
        return original(service, method, path, body, key)
    async def call(*args, **kwargs):
        return await broken(*args, **kwargs)
    services.call = call
    calls = len(services.calls)
    result = run(Engine(state, services).run(root['execution_id']))
    assert result['status'] == 'FAILED'
    assert result['children'][-1]['status'] == 'RUNNING'
    assert '待核验' in result['waiting_reason'] and needs_recovery(result)
    assert not any(c[1] == 'POST' for c in services.calls[calls:])
    services.call = original
    assert not needs_recovery(run(Engine(state, services).run(root['execution_id'])))


@pytest.mark.parametrize('invalid', ['terminal_tx','snapshot','balance','child_identity','failure_record'])
def test_terminal_recovery_rejects_unverified_results(state, invalid):
    services, root = refunded(state)
    if invalid == 'terminal_tx':
        async def valid(tx):
            return tx == 'TX-escrow'
        services.valid_tx = valid
    elif invalid == 'snapshot':
        services.order_body['task_id'] = 'TSK-other'
    elif invalid == 'balance':
        services.order_body['escrow_amount'] = 200
    elif invalid == 'failure_record':
        original = services.call
        async def call(*args, **kwargs):
            result = await original(*args, **kwargs)
            if args[0] == 'gateway' and '/failures/' in args[2]:
                return {**result, 'execution_id':'EXE-other'}
            return result
        services.call = call
    else:
        original = services.call
        async def call(*args, **kwargs):
            result = await original(*args, **kwargs)
            if args[1] == 'GET' and args[2].startswith('/executions/'):
                result['attempt'] = 1
            return result
        services.call = call
    calls = len(services.calls)
    result = run(Engine(state, services).run(root['execution_id']))
    assert result['children'][-1]['status'] == 'RUNNING' and needs_recovery(result)
    assert result['waiting_reason']
    assert not any(c[1] == 'POST' for c in services.calls[calls:])


def test_revision_recovers_late_result_only_with_matching_manifest(state):
    services, root = completed(state, '清洗并统计')
    last = root['children'][-1]
    manifest = [{k: o[k] for k in ('artifact_id', 'version', 'sha256')} for o in root['outputs']]
    services.order_body.update(status='REVISING', current_round=2)
    services.review = dict(review_id='REV-first', order_id=root['order_id'], round=1,
                           status='REJECTED', start_tx_id='TX-open', manifest=manifest[:-1],
                           votes=[dict(rejected_artifact_ids=[last['outputs'][0]['artifact_id']])])
    req = ReviseRequest(round=2, execution_id='EXE-revise', subtask_id=last['subtask_id'],
                        reason='复核统计', review_id='REV-first')
    root.update(status='RUNNING', outputs=[])
    last.update(status='RUNNING', outputs=[])
    eid = root['execution_id']
    state.put('execution', eid, root)
    engine = Engine(state, services)
    start = len(services.calls)
    with pytest.raises(Error, match='清单不一致'):
        run(engine.revise(eid, req, req.execution_id))
    assert state.get('execution', eid) == root
    services.review['manifest'] = manifest

    async def retry():
        return await asyncio.gather(*(engine.revise(eid, req, req.execution_id) for _ in range(2)))

    second, duplicate = run(retry())
    assert duplicate == second
    assert state.get('execution', eid)['status'] == 'COMPLETED'
    assert [c['execution_id'] for c in second['children']] == [root['children'][0]['execution_id']]
    assert second == run(engine.revise(eid, req, req.execution_id))
    assert not any(c[1] == 'POST' for c in services.calls[start:])
