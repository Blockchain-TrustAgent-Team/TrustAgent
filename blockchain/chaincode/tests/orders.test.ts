import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { Order } from '../models/order'
import { Receipt } from '../models/assets'
import { FinancePort, unavailableFinance } from '../ports/finance'
import { digest } from '../common/json'
import { actors, fixture, Harness, items, orderPayload, recordingFinance, rejects } from './harness'

test('默认生产入口拒绝未接入的 07；注册仍可独立使用', async () => {
  const { h, contract } = await fixture(unavailableFinance, false)
  const before = h.snapshot()
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload()), rejects('DEPENDENCY_UNAVAILABLE'))
  assert.equal(h.snapshot(), before)
  assert.equal(h.state.has('TASK/TSK-001'), false)
  assert.equal(typeof (contract as unknown as Record<string, unknown>).SubmitVote, 'undefined')
})

test('注册回执覆盖完整后端 payload，重复请求及换键重放返回原交易', async () => {
  const h = new Harness(), contract = new TrustAgentContract()
  const payload = { agent_id: 'AGT-test', name: '清洗', price: 100, capabilities: ['data_cleaning'],
    description: '服务介绍', service_key: 'org2-clean', org_id: 'ORG-002' }
  const original = await h.write(contract, actors.provider2, 'RegisterAgent', payload, 'register')
  assert.equal(original.request_hash, digest(payload))
  assert.equal(Object.hasOwn(original.result as object, 'description'), false)
  assert.deepEqual(await h.write(contract, actors.provider2, 'RegisterAgent', payload, 'register'), original)
  assert.deepEqual(await h.write(contract, actors.provider2, 'RegisterAgent', payload, 'alias'), original)
  assert.deepEqual(await h.query<Receipt>(contract, actors.provider2, 'GetRequestReceipt',
    { operation: 'RegisterAgent', idempotency_key: 'alias' }), original)
  await assert.rejects(h.write(contract, actors.provider2, 'RegisterAgent', { ...payload, name: '更改' }, 'alias'), rejects('CONFLICT'))
  await assert.rejects(h.query(contract, actors.provider3, 'GetRequestReceipt',
    { operation: 'RegisterAgent', idempotency_key: 'register' }), rejects('NOT_FOUND'))
})

test('组织、签名角色和请求体权限不能互相冒充', async () => {
  const { h, contract } = await fixture()
  const change = { agent_id: 'AGT-001', price: 20 }
  await assert.rejects(h.write(contract, actors.provider3, 'UpdateAgentPrice', change), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.service2, 'UpdateAgentPrice', change), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.provider2, 'UpdateAgentPrice', { ...change, role: 'PROVIDER' }), rejects('INVALID_ARGUMENT'))
  await assert.rejects(h.write(contract, { ...actors.provider2, role: 'CLIENT' }, 'UpdateAgentPrice', change), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, { ...actors.provider2, role: '' as never }, 'UpdateAgentPrice', change), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.platform, 'CreateOrderAndEscrow', orderPayload()), rejects('FORBIDDEN'))
})

test('价格必须是非负安全整数', async () => {
  const { h, contract } = await fixture()
  for (const price of [-1, 1.1, true, Number.MAX_SAFE_INTEGER + 1]) {
    await assert.rejects(h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price }), rejects('INVALID_ARGUMENT'))
  }
  await h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price: 0 })
})

test('订单锁价、任务唯一性与三种重放路径', async () => {
  const { h, contract } = await fixture()
  const original = h.get<Order>('ORDER/ORD-001')
  assert.equal(original.total_amount, 900)
  assert.equal(original.escrow_amount, 900)
  assert.equal(original.current_round, 1)
  for (const key of ['confirm', 'confirm-again']) {
    const receipt = await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(), key)
    assert.equal(receipt.tx_id, original.escrow_tx_id)
  }
  assert.deepEqual(h.get('TEST_FINANCE/ORD-001'), { escrows: 1, refunds: 0 })
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(items, { order_id: 'ORD-002' })), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(items, { total_amount: 1 }), 'confirm'), rejects('CONFLICT'))
  await h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price: 300 }, 'reprice')
  assert.deepEqual(h.get('ORDER/ORD-001'), original)
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(items,
    { order_id: 'ORD-002', task_id: 'TSK-002' })), rejects('PRICE_CHANGED'))
  const receipt = await h.query<Receipt>(contract, actors.provider2, 'GetRequestReceipt',
    { operation: 'UpdateAgentPrice', idempotency_key: 'reprice' })
  await h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price: 400 })
  assert.equal((receipt.result as { price: number }).price, 300)
  assert.deepEqual(await h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price: 300 }, 'reprice'), receipt)
})

test('订单查询按任务恢复、拒绝其他买家读取', async () => {
  const { h, contract } = await fixture()
  assert.deepEqual(await h.query(contract, actors.buyer, 'GetOrderByTask', { task_id: 'TSK-001' }), h.get('ORDER/ORD-001'))
  await assert.rejects(h.query(contract, actors.otherBuyer, 'GetOrder', { order_id: 'ORD-001' }), rejects('FORBIDDEN'))
  await assert.rejects(h.query(contract, actors.buyer, 'GetOrderByTask', { task_id: 'TSK-missing' }), rejects('NOT_FOUND'))
})

test('订单拒绝错误 DAG、重复 ID、错误组织、错误能力与哈希', async () => {
  const { h, contract } = await fixture(recordingFinance, false)
  const variants = [
    [items[0], items[0]],
    [{ ...items[0], dependencies: ['SUB-missing'] }],
    [{ ...items[0], dependencies: ['SUB-001'] }],
    [{ ...items[0], dependencies: ['SUB-002'] }, { ...items[1], dependencies: ['SUB-001'] }],
    [{ ...items[0], org_id: 'ORG-003' }],
    [{ ...items[0], capability: 'report' }],
  ]
  const before = h.snapshot()
  for (const parts of variants) await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(parts)))
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(items, { total_amount: 899 })), rejects('INVALID_ARGUMENT'))
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(items, { plan_hash: '0'.repeat(64) })), rejects('HASH_MISMATCH'))
  assert.equal(h.snapshot(), before)
})

test('合法分项相加溢出时拒绝，不静默舍入', async () => {
  const { h, contract } = await fixture(recordingFinance, false)
  await h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price: Number.MAX_SAFE_INTEGER })
  const parts = [{ ...items[0], price: Number.MAX_SAFE_INTEGER }, items[1]]
  const payload = { ...orderPayload(), items: parts, total_amount: Number.MAX_SAFE_INTEGER }
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', payload), rejects('INVALID_ARGUMENT'))
})

test('托管异常和空实现均不能留下订单或资金写集', async () => {
  for (const funds of [
    { ...recordingFinance, escrow: async (s: Parameters<FinancePort['escrow']>[0]) => { s.put('TEST-PARTIAL', { n: 1 }); throw new Error('test failure') } },
    { ...recordingFinance, escrow: async () => {} },
  ]) {
    const { h, contract } = await fixture(funds, false)
    const before = h.snapshot()
    await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload()))
    assert.equal(h.snapshot(), before)
  }
})

test('同任务并发确认只有一个提交有效', async () => {
  const { h, contract } = await fixture(recordingFinance, false)
  const a = h.begin(actors.buyer), b = h.begin(actors.buyer)
  await contract.CreateOrderAndEscrow(a.ctx, JSON.stringify(orderPayload()), 'parallel-a')
  await contract.CreateOrderAndEscrow(b.ctx, JSON.stringify(orderPayload(items, { order_id: 'ORD-002' })), 'parallel-b')
  a.commit()
  assert.throws(() => b.commit(), /MVCC_READ_CONFLICT/)
  assert.equal(h.state.has('ORDER/ORD-002'), false)
})

test('报价与建单竞争，旧报价交易不能提交', async () => {
  const { h, contract } = await fixture(recordingFinance, false)
  const pending = h.begin(actors.buyer)
  await contract.CreateOrderAndEscrow(pending.ctx, JSON.stringify(orderPayload()), 'before-reprice')
  await h.write(contract, actors.provider2, 'UpdateAgentPrice', { agent_id: 'AGT-001', price: 101 })
  assert.throws(() => pending.commit(), /MVCC_READ_CONFLICT/)
  assert.equal(h.state.has('ORDER/ORD-001'), false)
})
