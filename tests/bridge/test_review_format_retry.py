"""格式错误、有限纠正、持久暂停和人工恢复；不调用真实模型或链上投票。"""
import asyncio
import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from shared import llm
from ai.reviewer import audit
from ai.reviewer.main import create_app
from ai.reviewer.service import Reviewer
from ai.org3_agents.jobs import Journal
from ai.org3_agents.model import InvalidOutput, ModelUnavailable


def response(content, finish='stop'):
    return {'choices': [{'message': {'content': content}, 'finish_reason': finish}]}


def model(monkeypatch, value):
    monkeypatch.setattr(llm, 'json_request', lambda *a, **kw: value)
    return llm.JsonModel('https://example.test/v1', 'test', 'test-only')


@pytest.mark.parametrize('value,reason', [
    (response('{}', 'length'), '截断'),
    (response('{'), '非法 JSON'),
    (response('{}'), 'score: 缺少字段'),
    (response(json.dumps({'score': 999, 'comment': 'x', 'items': []})), 'score: 超过数值上限'),
    ({}, '缺少有效的模型文本响应'),
])
def test_specific_output_failure_without_raw_response(monkeypatch, value, reason):
    with pytest.raises(llm.ModelError) as caught:
        asyncio.run(model(monkeypatch, value).generate('system', {}, audit.RequirementGrade))
    assert reason in ';'.join(caught.value.validation_errors)


def test_validation_errors_do_not_echo_untrusted_values_or_extra_keys(monkeypatch):
    raw = json.dumps({'score': 'private-value', 'comment': 'x', 'items': [], 'private-key': 'secret'})
    with pytest.raises(llm.ModelError) as caught:
        asyncio.run(model(monkeypatch, response(raw)).generate('system', {}, audit.RequirementGrade))
    details = str(caught.value.validation_errors)
    assert 'private' not in details and 'secret' not in details
    assert 'score: 应为整数' in details
    assert '<extra>: 多余字段' in details


def test_corrected_output_succeeds_and_preserves_original_evidence(monkeypatch):
    calls = []
    def generate(system, content, schema, **kwargs):
        calls.append((system, content, kwargs))
        if len(calls) < 3:
            raise InvalidOutput('items.0.verdict: 枚举值不符合约定')
        return schema(score=95, comment='ok', items=[dict(index=0, verdict='PASS',
                      explanation='符合要求', artifact_ids=['ART-1'])]), {'model': 'test'}
    monkeypatch.setattr(audit, 'generate', generate)
    grade, metadata = audit.grade_requirements({'items': ['清洗']}, [{'filename': 'cleaned.csv'}], {'valid_rows': 4})
    assert grade.score == 95 and metadata['model_calls'] == 3
    assert all(c[2]['max_tokens'] == 6000 for c in calls)
    assert calls[0][1] == calls[2][1]
    assert 'items.0.verdict' in calls[1][0]


def test_format_calls_are_bounded_but_network_errors_are_not_format_retried(monkeypatch):
    generate = Mock(side_effect=InvalidOutput('response: 非法 JSON'))
    monkeypatch.setattr(audit, 'generate', generate)
    with pytest.raises(InvalidOutput, match='格式纠正已达上限'):
        audit.grade_requirements({}, [], {})
    assert generate.call_count == 3
    generate.reset_mock(side_effect=True)
    generate.side_effect = ModelUnavailable('连接异常')
    with pytest.raises(ModelUnavailable, match='连接异常'):
        audit.grade_requirements({}, [], {})
    assert generate.call_count == 1


def test_pause_survives_restart_and_explicit_resume_does_not_duplicate_vote(tmp_path, monkeypatch):
    store = Journal(tmp_path / 'jobs.sqlite3')
    request = {'review_id': 'REV-test', 'order_id': 'ORD-test', 'task_id': 'TSK-test', 'round': 1}
    worker = Reviewer(store, Mock())
    worker.accept(request, 'REV-test')
    evaluate = Mock(side_effect=InvalidOutput('格式纠正已达上限（共3次）：comment: 文本过长'))
    monkeypatch.setattr(worker, 'evaluate', evaluate)
    worker.run('REV-test', 'ephemeral-file-grant')
    job = store.get('REV-test')
    assert job['status'] == 'PENDING' and job['format_retry_exhausted']
    assert 'ai_report' not in job and not job.get('submitted')
    restarted = Reviewer(Journal(store.path), Mock())
    restarted.evaluate = evaluate
    restarted.run('REV-test')
    assert evaluate.call_count == 1
    monkeypatch.setenv('AI_REVIEWER_TOKEN', 'test-service-only')
    with monkeypatch.context() as patch:
        patch.setattr(restarted, 'run', lambda *args: None)  # 单独控制启动恢复与 HTTP 操作的时序
        with TestClient(create_app(restarted)) as client:
            path = '/api/v1/reviews/REV-test/retry'
            assert client.post(path, json={}).status_code == 401
            r = client.post(path, json={}, headers={'Authorization': 'Bearer test-service-only'})
            assert r.status_code == 200
            assert 'format_retry_exhausted' not in r.json()['data']
    assert evaluate.call_count == 1  # 解除暂停本身不在无文件授权时处理或投票
    restarted.run('REV-test', 'new-file-grant')
    assert evaluate.call_count == 2
    assert store.get('REV-test')['format_retry_exhausted']
    restarted._running.add('REV-test')
    with pytest.raises(HTTPException) as caught:
        restarted.retry_format('REV-test')
    assert caught.value.status_code == 409


def test_pending_reason_reaches_backend_report_error(monkeypatch):
    from backend.app.integrations import ai
    from backend.app.domain.common import Error
    monkeypatch.setattr(ai.remote, 'call', Mock(side_effect=[{'votes': []}, {
        'pending_reason': '格式纠正已达上限：items.0.explanation: 文本过长'}]))
    with pytest.raises(Error) as caught:
        ai.archive_report('REV-test')
    assert 'items.0.explanation: 文本过长' in caught.value.message


def test_resumed_review_commits_once_and_cannot_reset_saved_report(tmp_path, monkeypatch):
    from ai.reviewer import service
    worker = Reviewer(Journal(tmp_path / 'jobs.sqlite3'), Mock())
    request = {'review_id': 'REV-test', 'order_id': 'ORD-test', 'task_id': 'TSK-test',
               'round': 1, 'artifact_manifest_hash': 'a' * 64}
    job = worker.accept(request, 'REV-test')
    job.update(format_retry_exhausted=True, pending_reason='格式纠正已达上限')
    worker.store.save(job)
    worker.retry_format('REV-test')
    report = {'decision': 'APPROVE', 'total_score': 95, 'rejected_artifact_ids': []}
    worker.evaluate = Mock(return_value=report)
    worker.verify = Mock()
    worker.ledger = Mock(return_value={})
    def commit(remote, store, job, **kwargs):
        assert kwargs['key'] == 'REV-test-ai-vote'
        assert kwargs['body']['report_hash'] == job['report_hash']
        job['submitted'] = True
    committed = Mock(side_effect=commit)
    monkeypatch.setattr(service, 'commit_once', committed)
    worker.run('REV-test', 'new-file-grant')
    worker.run('REV-test', 'same-file-grant')
    assert committed.call_count == 1
    assert worker.store.get('REV-test')['status'] == 'COMPLETED'
    with pytest.raises(HTTPException):
        worker.retry_format('REV-test')


def test_backend_retry_requires_own_open_review(monkeypatch):
    from backend.app.api import bridge
    from backend.app.api.common import current_actor, install_errors
    from backend.app.models import Review
    from backend.app.domain.common import Actor
    review = SimpleNamespace(order_id='ORD-test', status='OPEN')
    order = SimpleNamespace(user_id='USR-1', status='REVIEWING')
    @contextmanager
    def transaction():
        yield SimpleNamespace(session=SimpleNamespace(get=lambda cls, identity: review if cls is Review else order))
    monkeypatch.setattr(bridge, 'transaction', transaction)
    remote = Mock(return_value={})
    dispatch = Mock(return_value={'status': 'PENDING'})
    monkeypatch.setattr(bridge.remote, 'call', remote)
    monkeypatch.setattr(bridge.ai, 'request_review', dispatch)
    app = FastAPI()
    @app.middleware('http')
    async def request_id(request, call_next):
        request.state.request_id = 'test-request'
        return await call_next(request)
    install_errors(app)
    app.include_router(bridge.users, prefix='/api/v1')
    actor = Actor('USR-1', 'ORG-001', 'CLIENT')
    app.dependency_overrides[current_actor] = lambda: actor
    with TestClient(app) as client:
        path = '/api/v1/reviews/REV-test/ai-retry'
        assert client.post(path, json={}).status_code == 200
        assert dispatch.call_count == 1
        order.user_id = 'OTHER'
        assert client.post(path, json={}).status_code == 403
        order.user_id = 'USR-1'
        review.status = 'APPROVED'
        assert client.post(path, json={}).status_code == 409
        assert dispatch.call_count == 1
