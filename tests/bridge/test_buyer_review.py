"""新规则：AI 只读参考，不阻塞终态、不提交票；旧轮次继续兼容。"""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from backend.app.domain.common import Error, digest
from backend.app.integrations import ai
from backend.app.models import Order
from backend.app import workflow
from ai.org3_agents.jobs import Journal
from ai.reviewer.service import Reviewer


def test_ai_reference_completes_without_any_vote_submission(tmp_path, monkeypatch):
    worker = Reviewer(Journal(tmp_path / 'jobs.sqlite3'), Mock())
    r = dict(review_id='REV-test', order_id='ORD-test', task_id='TSK-test', round=1)
    worker.accept(r, 'REV-test')
    report = dict(decision='REJECT', total_score=40, rejected_artifact_ids=['ART-test'])
    monkeypatch.setattr(worker, 'evaluate', Mock(return_value=report))
    monkeypatch.setattr(worker, 'ledger', Mock(return_value={'review_policy': 'BUYER_V1'}))
    commit = Mock(side_effect=AssertionError('new policy must never cast an AI vote'))
    monkeypatch.setattr('ai.reviewer.service.commit_once', commit)
    worker.run('REV-test', 'test-only-grant')
    saved = worker.store.get('REV-test')
    assert saved['status'] == 'COMPLETED' and saved['reference_only']
    assert saved['ai_report']['decision'] == 'REJECT'
    assert not saved.get('submitted')
    commit.assert_not_called()


@pytest.mark.parametrize('policy', ['BUYER_V1', 'MULTI_V1'])
def test_workflow_new_policy_does_not_call_ai_or_wait_for_it(monkeypatch, policy):
    order = SimpleNamespace(status='REVIEWING', order_id='ORD-test')
    review = SimpleNamespace(status='OPEN', review_id='REV-test')
    root = SimpleNamespace(status='COMPLETED', execution_id='EXE-test')
    db = Mock()
    db.get.return_value = order
    db.scalar.side_effect = [review, root, review]
    @contextmanager
    def transaction():
        yield SimpleNamespace(session=db)
    monkeypatch.setattr(workflow, 'transaction', transaction)
    monkeypatch.setattr(workflow, 'sync_review', lambda rid: dict(status='OPEN', votes=[], review_policy=policy))
    request = Mock()
    terminal = Mock()
    monkeypatch.setattr(workflow.ai, 'request_review', request)
    monkeypatch.setattr(workflow.chain, 'reconcile_terminal', terminal)
    workflow.advance_order('ORD-test')
    assert request.call_count == (0 if policy == 'BUYER_V1' else 1)
    terminal.assert_called_once_with('ORD-test')


def test_reference_report_checks_manifest_and_digest_without_chain_ai_vote(monkeypatch):
    fields = dict(review_id='REV-test', order_id='ORD-test', round=1, artifact_manifest_hash='a'*64)
    ledger = dict(fields, review_policy='BUYER_V1', start_tx_id='b'*64, votes=[])
    report = dict(fields, decision='APPROVE', requirement_reviews=[])
    job = dict(status='COMPLETED', reference_only=True, ai_report=report, report_hash=digest(report))
    monkeypatch.setattr(ai.remote, 'call', Mock(side_effect=[ledger, job]))
    verified = Mock()
    monkeypatch.setattr(ai.remote, 'verify_tx', verified)
    assert ai.archive_report('REV-test')['reference_only']
    verified.assert_called_once_with('b'*64)  # 只核验开启验收交易，不要求或制造 AI 票
    job['report_hash'] = 'c'*64
    ai.remote.call.side_effect = [ledger, job]
    with pytest.raises(Error, match='摘要不一致'):
        ai.archive_report('REV-test')


def test_advice_is_optional_and_missing_job_does_not_become_failure(monkeypatch):
    monkeypatch.setattr(ai.remote, 'call', Mock(side_effect=[
        dict(review_policy='BUYER_V1', start_tx_id='b'*64), Error(404, '记录不存在')]))
    monkeypatch.setattr(ai.remote, 'verify_tx', Mock())
    with pytest.raises(Error, match='不影响买家验收'):
        ai.archive_report('REV-test')
