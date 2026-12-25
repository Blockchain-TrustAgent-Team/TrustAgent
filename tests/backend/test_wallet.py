import pytest
from datetime import UTC, datetime, timedelta
from sqlalchemy.orm import Session

from backend.app.integrations import remote
from backend.app.models import BlockchainTransaction, Order, PointTransaction, Task, TaskPlan


@pytest.mark.parametrize("username,wallet_id", [("buyer1", "USR-001"), ("provider2", "ORG-002")])
def test_wallet_uses_authenticated_account(client, headers, monkeypatch, username, wallet_id):
    def gateway(target, path, **kwargs):
        assert target == remote.GATEWAY and path == "/wallets/" + wallet_id
        assert kwargs["user"] == ("USR-001" if username == "buyer1" else "USR-003")
        return dict(wallet_id=wallet_id, available_balance=100, frozen_balance=0)
    monkeypatch.setattr(remote, "call", gateway)
    assert client.get("/api/v1/wallet").status_code == 401
    response = client.get("/api/v1/wallet", headers=headers(username))
    assert response.status_code == 200
    assert response.json()["data"]["wallet_id"] == wallet_id


@pytest.fixture
def wallet_history(engine):
    # 仅在测试独立 schema 中构造查询数据，不触发真实资金或网关调用。
    with Session(engine) as db, db.begin():
        db.add(Task(task_id='TSK-wallet', user_id='USR-001', title='流水排序测试',
                    description='test-only', task_type='TEST', requirements=[], status='CONFIRMING'))
        db.flush()
        db.add(TaskPlan(plan_id='PLN-wallet', task_id='TSK-wallet', task_revision=1, version=1,
                        plan_content={}, plan_hash='a'*64, status='QUOTED', total_amount=10))
        db.flush()
        db.add(Order(order_id='ORD-wallet', task_id='TSK-wallet', plan_id='PLN-wallet',
                     user_id='USR-001', total_amount=10, escrow_amount=0, status='CONFIRMING'))
        db.flush()
        start = datetime(2025, 1, 1, tzinfo=UTC)
        records = [
            ('PT-z-old', 0, 'USR-001', 'VALID'),
            ('PT-a-new', 2, 'USR-001', 'VALID'),
            ('PT-d-tie', 1, 'USR-001', 'VALID'),
            ('PT-b-tie', 1, 'USR-001', 'VALID'),
            ('PT-other', 3, 'USR-002', 'VALID'),
            ('PT-org', 3, 'ORG-002', 'VALID'),
            ('PT-invalid', 4, 'USR-001', 'INVALID'),
            ('PT-unknown', 5, 'USR-001', 'UNKNOWN'),
        ]
        for n, (identity, day, owner, status) in enumerate(records, 1):
            tx = f'{n:064x}'
            db.add(BlockchainTransaction(id=f'BTX-wallet-{n}', tx_id=tx,
                   business_id='ORD-wallet', tx_type='CreateOrderAndEscrow',
                   request_id=f'REQ-wallet-{n}', request_hash='a'*64, status=status))
            db.add(PointTransaction(id=identity, wallet_id=owner, order_id='ORD-wallet',
                   amount=10, type='INCOME' if owner.startswith('ORG') else 'ESCROW',
                   tx_id=tx, created_at=start+timedelta(days=day)))


def test_wallet_history_is_newest_first_with_stable_cursor_pagination(client, headers, wallet_history):
    auth = headers()
    first = client.get('/api/v1/wallet/transactions?limit=2', headers=auth).json()['data']
    assert [r['id'] for r in first['items']] == ['PT-a-new', 'PT-d-tie']
    assert first['next_cursor'] == 'PT-d-tie'
    second = client.get('/api/v1/wallet/transactions', params={
        'limit': 2, 'cursor': first['next_cursor']}, headers=auth).json()['data']
    assert [r['id'] for r in second['items']] == ['PT-b-tie', 'PT-z-old']
    assert second['next_cursor'] is None
    all_rows = client.get('/api/v1/wallet/transactions', headers=auth).json()['data']['items']
    assert [r['id'] for r in all_rows] == ['PT-a-new', 'PT-d-tie', 'PT-b-tie', 'PT-z-old']


def test_wallet_history_cursor_must_belong_to_current_visible_account(client, headers, wallet_history):
    for cursor in ['not-found', 'PT-other', 'PT-org', 'PT-invalid', 'PT-unknown']:
        response = client.get('/api/v1/wallet/transactions', params={'cursor': cursor}, headers=headers())
        assert response.status_code == 422
        assert response.json()['message'] == '无效的积分流水游标'
    rows = client.get('/api/v1/wallet/transactions', headers=headers('provider2')).json()['data']['items']
    assert [r['id'] for r in rows] == ['PT-org']


def test_new_history_entry_between_pages_does_not_shift_the_next_page(client, headers, wallet_history, engine):
    auth = headers()
    first = client.get('/api/v1/wallet/transactions?limit=2', headers=auth).json()['data']
    with Session(engine) as db, db.begin():
        tx = 'f'*64
        db.add(BlockchainTransaction(id='BTX-new', tx_id=tx, business_id='ORD-wallet',
               tx_type='CreateOrderAndEscrow', request_id='REQ-new', request_hash='a'*64, status='VALID'))
        db.add(PointTransaction(id='PT-inserted', wallet_id='USR-001', order_id='ORD-wallet',
               amount=10, type='ESCROW', tx_id=tx, created_at=datetime(2025, 1, 10, tzinfo=UTC)))
    second = client.get('/api/v1/wallet/transactions', params={
        'limit': 2, 'cursor': first['next_cursor']}, headers=auth).json()['data']
    assert [r['id'] for r in second['items']] == ['PT-b-tie', 'PT-z-old']
    newest = client.get('/api/v1/wallet/transactions?limit=1', headers=auth).json()['data']
    assert newest['items'][0]['id'] == 'PT-inserted'
