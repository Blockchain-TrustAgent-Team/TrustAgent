import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { Failure, History } from '../models/assets'
import { Order } from '../models/order'
import { actors, evidencePayload, failurePayload, fixture, items, recordingFinance, rejects, complete, startRoundTwoFixture } from './harness'

test('首次失败重放不累加，第二次失败只调用一次退款接口', async () => {
  const { h, contract } = await fixture()
  const first = await h.write(contract, actors.service2, 'RecordFailure', failurePayload(), 'first')
  assert.deepEqual(await h.write(contract, actors.service2, 'RecordFailure', failurePayload(), 'first'), first)
  assert.deepEqual(await h.write(contract, actors.service2, 'RecordFailure', failurePayload(), 'alias'), first)
  assert.deepEqual(h.get('TEST_FINANCE/ORD-001'), { escrows: 1, refunds: 0 })
  const second = await h.write(contract, actors.service2, 'RecordFailure', failurePayload(2), 'second')
  assert.deepEqual(await h.write(contract, actors.service2, 'RecordFailure', failurePayload(2), 'retry-after-refund'), second)
  assert.deepEqual(h.get('TEST_FINANCE/ORD-001'), { escrows: 1, refunds: 1 })
  const order = h.get<Order>('ORDER/ORD-001')
  assert.equal(order.status, 'REFUNDED')
  assert.equal(order.total_amount, 900)
  assert.equal(order.escrow_amount, 0)
  assert.equal(order.refund_tx_id, second.tx_id)
  assert.equal(order.refund_reason, 'EXECUTION_FAILED')
  assert.deepEqual(await h.query<Failure>(contract, actors.buyer, 'GetFailure',
    { order_id: 'ORD-001', round: 1, subtask_id: 'SUB-001', attempt: 2 }), second.result)
})

test('缺少第一次失败、重复执行编号、越权及旧轮次被拒绝', async () => {
  const { h, contract } = await fixture()
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(2)), rejects('NOT_FOUND'))
  await assert.rejects(h.write(contract, actors.service3, 'RecordFailure', failurePayload()), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.platform, 'RecordFailure', failurePayload()), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(1, { round: 2 })), rejects('INVALID_STATE'))
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload())
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(2, { execution_id: 'EXE-1' })), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(1, { error_code: 'OTHER_ERROR' })), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(3)), rejects('INVALID_ARGUMENT'))
})

test('超时、未知和资源暂不可用不作为失败', async () => {
  const { h, contract } = await fixture()
  const before = h.snapshot()
  for (const error_code of ['TIMEOUT', 'REVIEW_TIMEOUT', 'TX_UNKNOWN', 'PENDING', 'FILE_UNAVAILABLE']) {
    await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(1, { error_code })), rejects('INVALID_ARGUMENT'))
  }
  assert.equal(h.snapshot(), before)
})

test('部分交付仍可记失败，全部必交成果齐备后不能记失败', async () => {
  const { h, contract } = await fixture()
  await h.write(contract, actors.service2, 'SubmitEvidence', evidencePayload(items[0], 'cleaned_table'))
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload())
  await h.write(contract, actors.service2, 'SubmitEvidence', evidencePayload(items[0], 'change_log'))
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(2)), rejects('INVALID_STATE'))
  assert.deepEqual(h.get('TEST_FINANCE/ORD-001'), { escrows: 1, refunds: 0 })
})

test('07 缺失或退款抛错时，第二次失败与所有暂存写入一起回滚', async () => {
  const { h, contract } = await fixture()
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload())
  const before = h.snapshot()
  for (const target of [new TrustAgentContract(), new TrustAgentContract({ ...recordingFinance,
    async refund(s) { s.put('TEST-PARTIAL-REFUND', { n: 1 }); throw new Error('refund failed') },
  }), new TrustAgentContract({ ...recordingFinance, async refund() {} })]) {
    await assert.rejects(h.write(target, actors.service2, 'RecordFailure', failurePayload(2)))
    assert.equal(h.snapshot(), before)
  }
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload(2))
})

test('失败与退款同 tx 的两个动作完整保留，历史分页不漏不重', async () => {
  const { h, contract } = await fixture()
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload())
  const second = await h.write(contract, actors.service2, 'RecordFailure', failurePayload(2))
  const record = h.get<History>(`HISTORY/ORD-001/${second.tx_id}`)
  assert.deepEqual(record.actions.map(a => a.type), ['EXECUTION_FAILURE_RECORDED', 'ORDER_REFUNDED'])
  const all: History[] = []
  let cursor: string | null = null
  do {
    const page: { items: History[]; next_cursor: string | null } = await h.query(contract, actors.buyer, 'GetOrderHistory',
      { order_id: 'ORD-001', limit: 1, ...(cursor ? { cursor } : {}) })
    all.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  assert.equal(all.length, 3)
  assert.equal(new Set(all.map(i => i.tx_id)).size, 3)
})

test('已退款后新失败和存证被拒绝，旧记录仍可查', async () => {
  const { h, contract } = await fixture()
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload())
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload(2))
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(1,
    { subtask_id: 'SUB-002', execution_id: 'EXE-other' })), rejects('INVALID_STATE'))
  await assert.rejects(h.write(contract, actors.service3, 'SubmitEvidence', evidencePayload(items[2])), rejects('INVALID_STATE'))
})

test('最后一项成果与第二次失败并发，两个提交顺序都只能生效一个', async () => {
  for (const evidenceFirst of [true, false]) {
    const { h, contract } = await fixture()
    await h.write(contract, actors.service2, 'RecordFailure', failurePayload(1,
      { subtask_id: 'SUB-002', execution_id: 'EXE-analysis-1' }))
    const evidenceTx = h.begin(actors.service2), failureTx = h.begin(actors.service2)
    await contract.SubmitEvidence(evidenceTx.ctx, JSON.stringify(evidencePayload(items[1], 'analysis')), 'racing-evidence')
    await contract.RecordFailure(failureTx.ctx, JSON.stringify(failurePayload(2,
      { subtask_id: 'SUB-002', execution_id: 'EXE-analysis-2' })), 'racing-failure')
    const [winner, loser] = evidenceFirst ? [evidenceTx, failureTx] : [failureTx, evidenceTx]
    winner.commit()
    assert.throws(() => loser.commit(), /MVCC_READ_CONFLICT/)
    assert.equal(h.get<Order>('ORDER/ORD-001').status, evidenceFirst ? 'ESCROWED' : 'REFUNDED')
  }
})

test('第二轮失败次数独立，非重做项及旧轮失败不得追加', async () => {
  const { h, contract } = await fixture()
  const manifest = await complete(h, contract)
  startRoundTwoFixture(h, manifest)
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(1, { round: 2 })), rejects('INVALID_STATE'))
  await assert.rejects(h.write(contract, actors.service3, 'RecordFailure', failurePayload(1,
    { subtask_id: 'SUB-003', round: 1 })), rejects('INVALID_STATE'))
  await h.write(contract, actors.service3, 'RecordFailure', failurePayload(1,
    { subtask_id: 'SUB-003', round: 2, execution_id: 'EXE-r2-1' }))
  await h.write(contract, actors.service3, 'RecordFailure', failurePayload(2,
    { subtask_id: 'SUB-003', round: 2, execution_id: 'EXE-r2-2' }))
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REFUNDED')
})
