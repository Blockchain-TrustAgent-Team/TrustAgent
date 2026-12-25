const test = require('node:test')
const assert = require('node:assert/strict')
const {readFileSync} = require('node:fs')
const {join} = require('node:path')
const ts = require('typescript')
const source = readFileSync(join(__dirname, '../src/display.ts'), 'utf8')
const compiled = ts.transpileModule(source, {compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText
const display = {}
new Function('exports', compiled)(display)

test('actual backend validation field determines confirmation status', () => {
  assert.equal(display.transactionStatus({validation_status:'VALID', block_number:23}), 'VALID')
  assert.equal(display.label('tx', 'VALID'), '已确认')
  assert.equal(display.transactionStatus({validation_status:'UNKNOWN', status:'VALID'}), 'UNKNOWN')
  assert.equal(display.unresolved({validation_status:'UNKNOWN'}), true)
  assert.equal(display.transactionStatus({status:'SETTLED'}), undefined)
  assert.equal(display.transactionStatus({}), undefined)
})

test('timeline describes combined vote and settlement without losing either action', () => {
  const row = {tx_type:'SubmitVote', actions:['SubmitVote','ORDER_SETTLED']}
  assert.equal(display.transactionTitle(row), '验收投票与自动结算')
  assert.match(display.transactionExplanation(row), /同时记录/)
  assert.equal(display.transactionTitle({tx_type:'SubmitEvidence'}), '交付成果存证')
  assert.equal(display.transactionTitle({tx_type:'StartReview'}), '开启成果验收')
  assert.equal(display.transactionTitle({tx_type:'UnexpectedOperation'}), '链上操作')
})

test('wallet payment and user identity have readable business labels', () => {
  assert.equal(display.label('type','PAYMENT'), '订单支付')
  assert.equal(display.accountName({display_name:'USR-001',role:'CLIENT'}), '买家用户')
  assert.equal(display.organizationName({org_id:'ORG-002'},{'ORG-002':'智数科技'}), '智数科技')
  assert.equal(display.organizationName({org_id:'ORG-other'}), '组织名称暂不可用')
})

test('organization directory names override old role descriptions without inventing organization names', () => {
  assert.equal(display.organizationName({org_id:'ORG-002',org_name:'数据清洗与统计组织'}, {'ORG-002':'新登记名称'}), '新登记名称')
  assert.equal(display.organizationName({org_id:'ORG-003',organization:{name:'实际组织'}}), '实际组织')
  assert.match(display.walletExplanation('PAYMENT'), /不会再次扣减/)
  assert.match(display.walletExplanation('ESCROW'), /尚未支付/)
  assert.match(display.walletExplanation('REFUND'), /退回可用余额/)
})

test('wallet changes identify both balances without charging available points twice', () => {
  const texts=type=>display.walletChanges(type,300).map(change=>change.text)
  assert.deepEqual(texts('ESCROW'),['可用积分 −300 积分','冻结积分 +300 积分'])
  assert.deepEqual(texts('REFUND'),['可用积分 +300 积分','冻结积分 −300 积分'])
  assert.deepEqual(texts('PAYMENT'),['冻结积分 −300 积分'])
  assert.deepEqual(texts('INCOME'),['可用积分 +300 积分'])
  assert.deepEqual(texts('UNKNOWN'),['流水金额 300 积分'])
})

test('execution times follow the latest attempt, including recovered terminal events', () => {
  const logs=[
    {seq:1,event_type:'AGENT_STARTED',execution_id:'EXE-first',occurred_at:'2026-12-23T10:00:00Z',payload:{subtask_id:'SUB-one',round:1,attempt:1}},
    {seq:2,event_type:'AGENT_FAILED',execution_id:'EXE-first',occurred_at:'2026-12-23T10:01:00Z'},
    {seq:3,event_type:'AGENT_STARTED',execution_id:'EXE-retry',occurred_at:'2026-12-23T10:02:00Z',payload:{subtask_id:'SUB-one',round:1,attempt:2}},
    {seq:4,event_type:'AGENT_COMPLETED',execution_id:'EXE-retry',occurred_at:'2026-12-23T10:03:00Z',payload:{status:'COMPLETED'}},
  ]
  const timing=display.executionTiming({subtask_id:'SUB-one'},logs)
  assert.equal(timing.execution_id,'EXE-retry')
  assert.equal(timing.attempt,2)
  assert.equal(timing.started_at,logs[2].occurred_at)
  assert.equal(timing.ended_at,logs[3].occurred_at)
  assert.deepEqual(display.executionTiming({subtask_id:'SUB-one',round:2},logs),{})
  assert.deepEqual(display.executionTiming({subtask_id:'SUB-other'},logs),{})
})
