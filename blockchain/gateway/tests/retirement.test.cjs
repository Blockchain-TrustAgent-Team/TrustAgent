const {test}=require('node:test');
const assert=require('node:assert/strict');
const {normalizeRetireAgentRequest}=require('../dist/business/agents');
const {normalizeAgentResponse}=require('../dist/business/agent-response');
const {primaryBusinessReference,extractBusinessRefs}=require('../dist/storage/business-refs');
const provider={actor_id:'USR-003',msp_id:'Org2MSP',role:'PROVIDER',org_id:'ORG-002',signer_id:'provider2'};

test('retirement uses authenticated provider and exact fields',()=>{
 assert.deepEqual(normalizeRetireAgentRequest({agent_id:'AGT-test'},provider),{agent_id:'AGT-test'});
 assert.throws(()=>normalizeRetireAgentRequest({agent_id:'AGT-test'},{...provider,role:'CLIENT'}));
 assert.throws(()=>normalizeRetireAgentRequest({agent_id:'AGT-test',org_id:'ORG-003'},provider));
 assert.throws(()=>normalizeRetireAgentRequest({agent_id:'AGT-test',status:'AVAILABLE'},provider));
 assert.equal(primaryBusinessReference('RetireAgent',{agent_id:'AGT-test'}),'AGT-test');
});
test('agent query preserves retired status and original transaction reference',()=>{
 const row={agent_id:'AGT-test',org_id:'ORG-002',name:'CleanBot',price:100,capabilities:['data_cleaning'],
  status:'RETIRED',retirement_tx_id:'a'.repeat(64),retired_at:'2026-12-24T00:00:00Z'};
 const result=normalizeAgentResponse('AGT-test',row);
 assert.equal(result.retirement_tx_id,row.retirement_tx_id);
 assert.equal(result.status,'RETIRED');
});
