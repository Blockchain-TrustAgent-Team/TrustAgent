import pytest
from backend.app.domain.common import Actor,Error,digest
from backend.app.integrations import remote

actor=Actor('USR-003','ORG-002','PROVIDER')
payload={'agent_id':'AGT-test','org_id':'ORG-002'}

@pytest.mark.parametrize('status,code,result',[(409,5001,'REJECTED'),(422,5001,'REJECTED'),(503,5001,'UNKNOWN')])
def test_only_explicit_remote_rejection_is_final(monkeypatch,status,code,result):
    def call(*args,**kwargs):
        assert args[1]=='/agents/AGT-test/retire'
        assert kwargs['body']=={} and kwargs['method']=='POST'
        raise Error(status,'test',code)
    monkeypatch.setattr(remote,'call',call)
    response=remote.RegistryAdapter().submit(actor,'test-key','RetireAgent',payload)
    assert response.status==result and response.tx_id is None


def test_receipt_mismatch_is_not_interpreted_as_unsubmitted(monkeypatch):
    monkeypatch.setattr(remote,'call',lambda *a,**kw: {'business_id':'AGT-other','tx_id':'a'*64})
    with pytest.raises(Error):
        remote.RegistryAdapter().submit(actor,'test-key','RetireAgent',payload)


def test_retirement_recovers_original_transaction_from_agent(monkeypatch):
    txid='a'*64
    monkeypatch.setattr(remote,'call',lambda *a,**kw: dict(payload,status='RETIRED',retirement_tx_id=txid))
    monkeypatch.setattr(remote,'business_transaction',lambda *a: dict(tx_id=txid,business_id='AGT-test',
        tx_type='RetireAgent',validation_status='VALID',block_number=4))
    receipt=remote.RegistryAdapter().lookup(actor,'test-key','RetireAgent',payload,None)
    assert receipt.status=='VALID' and receipt.tx_id==txid and receipt.request_hash==digest(payload)
