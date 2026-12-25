"""真实 PostgreSQL/HTTP；链上回执为隔离测试替身。"""
from unittest.mock import Mock
import pytest
from sqlalchemy import select,func
from sqlalchemy.orm import Session
from backend.app.core.wiring import get_catalog, transaction
from backend.app.domain.common import Actor,digest,new_id
from backend.app.models import Agent,BlockchainTransaction,Order,OrderItem
from backend.app.services.catalog import Verification
from tests.backend.test_registry import registry,REGISTRATION


def valid(actor,key,operation,payload):
    return Verification(payload['agent_id'],operation,digest(payload),'VALID',new_id('TX'))


def test_retirement_and_new_registration_preserve_history(client,headers,registry,engine,monkeypatch):
    from backend.app.integrations import ai
    from backend.app import workflow
    registry.submit.side_effect=valid
    auth=headers('provider2')
    registered=client.post('/api/v1/agents',json=REGISTRATION,headers=auth)
    aid=registered.json()['data']['agent_id']
    path='/api/v1/agents/'+aid+'/retire'
    assert client.post(path,json={},headers=headers('provider3')).status_code==403
    assert client.post(path,json={},headers=headers()).status_code==403
    assert client.post(path,json={'org_id':'ORG-003'},headers=auth).status_code==422
    registry.submit.side_effect=TimeoutError
    pending=client.post(path,json={},headers=auth)
    assert pending.status_code==202
    actor,key,op,payload=registry.submit.call_args.args
    assert op=='RetireAgent'
    assert client.post('/api/v1/agents',json=REGISTRATION,headers=headers('provider2')).status_code==409
    registry.lookup.return_value=Verification(aid,op,digest(payload),'UNKNOWN')
    assert client.post(path,json={},headers=auth).status_code==202
    registry.lookup.return_value=valid(actor,key,op,payload)
    monkeypatch.setattr(workflow,'get_catalog',client.app.dependency_overrides[get_catalog])
    assert workflow.recover_catalog()==(1,0)
    assert client.post(path,json={},headers=auth).json()['data']['status']=='VALID'
    assert client.get('/api/v1/agents/'+aid,headers=headers()).json()['data']['status']=='RETIRED'
    # 后台在线状态回查不能重新激活已下架记录。
    assert ai.sync_agent(aid)['status']=='RETIRED'
    assert client.patch('/api/v1/agents/'+aid+'/price',json={'price':123},headers=headers('provider2')).status_code==409
    registry.submit.side_effect=valid
    new=client.post('/api/v1/agents',json=REGISTRATION,headers=headers('provider2'))
    assert new.status_code==201,new.text
    assert new.json()['data']['agent_id']!=aid
    with Session(engine) as db:
        assert db.get(Agent,aid).status=='RETIRED'
        assert db.scalar(select(func.count()).select_from(Agent).where(Agent.service_key==REGISTRATION['service_key']))==2
    monkeypatch.setenv('ORG2_CALLER_TOKEN','test-org2')
    monkeypatch.setenv('ORG3_AGENTS_TOKEN','test-org3')
    directory=client.get('/api/v1/internal/agent-bindings',headers={'Authorization':'Bearer test-org2'}).json()['data']['items']
    assert {a['agent_id'] for a in directory if a['service_key']==REGISTRATION['service_key']}=={new.json()['data']['agent_id']}


@pytest.mark.parametrize('status',['CONFIRMING','ESCROWED','REVIEWING','REVISING'])
def test_open_orders_block_retirement(client,headers,registry,quoted,engine,status):
    task,body=quoted()
    response=client.post('/api/v1/tasks/'+task+'/confirm',json=body,headers=headers())
    assert response.status_code==202
    oid=response.json()['data']['order_id']
    with Session(engine) as db,db.begin():
        order=db.get(Order,oid)
        order.status=status
        order.escrow_amount=0 if status=='CONFIRMING' else order.total_amount
        if status!='CONFIRMING':order.escrow_tx_id='tx-test'
        aid=db.scalar(select(OrderItem.agent_id).where(OrderItem.order_id==oid,OrderItem.org_id=='ORG-002'))
    result=client.post('/api/v1/agents/'+aid+'/retire',json={},headers=headers('provider2'))
    assert result.status_code==409,result.text
    registry.submit.assert_not_called()


def test_definitive_rejection_releases_retirement_intent(client,headers,registry):
    registry.submit.side_effect=valid
    aid=client.post('/api/v1/agents',json=REGISTRATION,headers=headers('provider2')).json()['data']['agent_id']
    registry.submit.side_effect=lambda a,k,op,p: Verification(p['agent_id'],op,digest(p),'REJECTED')
    assert client.post('/api/v1/agents/'+aid+'/retire',json={},headers=headers('provider2')).status_code==409
    registry.submit.side_effect=valid
    assert client.post('/api/v1/agents/'+aid+'/retire',json={},headers=headers('provider2')).status_code==200
