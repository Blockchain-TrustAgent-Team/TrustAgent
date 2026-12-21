import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { Wallet } from '../models/wallet'
import { Order } from '../models/order'
import { finance } from '../services/finance'
import { actors, Harness, items, orderPayload, failurePayload, rejects } from './harness'

async function setup() {
  const h = new Harness(), contract = new TrustAgentContract(finance)
  h.seed('WALLET/USR-001', { wallet_id: 'USR-001', owner_id: 'USR-001', owner_msp: 'Org1MSP',
    available_balance: 10000, frozen_balance: 0 } satisfies Wallet)
  for (const item of items) await h.write(contract,
    item.org_id === 'ORG-002' ? actors.provider2 : actors.provider3,
    'RegisterAgent', { agent_id: item.agent_id, name: item.capability, org_id: item.org_id,
      capabilities: [item.capability], price: item.price })
  return { h, contract }
}

test('real finance freezes 900 and idempotent replay does not freeze twice', async () => {
  const { h, contract } = await setup()
  const first = await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(), 'order-key')
  const wallet = h.get<Wallet>('WALLET/USR-001')
  assert.deepEqual([wallet.available_balance, wallet.frozen_balance], [9100, 900])
  assert.equal(h.get<Order>('ORDER/ORD-001').escrow_tx_id, first.tx_id)
  await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(), 'order-key')
  assert.deepEqual(h.get<Wallet>('WALLET/USR-001'), wallet)
})

test('insufficient balance or missing wallet leaves no order, task or receipt', async () => {
  const { h, contract } = await setup()
  h.seed('WALLET/USR-001', { ...h.get<Wallet>('WALLET/USR-001'), available_balance: 899 })
  const before = h.snapshot()
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload()))
  assert.equal(h.snapshot(), before)
  assert.equal(h.state.has('TASK/TSK-001'), false)
  const { h: empty, contract: emptyContract } = await setup()
  const missing = orderPayload(items, { order_id: 'ORD-002' })
  const unchanged = empty.snapshot()
  await assert.rejects(empty.write(emptyContract, actors.otherBuyer, 'CreateOrderAndEscrow', missing), rejects('NOT_FOUND'))
  assert.equal(empty.snapshot(), unchanged)
})

test('second confirmed execution failure refunds exactly this order', async () => {
  const { h, contract } = await setup()
  await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload())
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload(1))
  assert.equal(h.get<Wallet>('WALLET/USR-001').frozen_balance, 900)
  await h.write(contract, actors.service2, 'RecordFailure', failurePayload(2))
  const wallet = h.get<Wallet>('WALLET/USR-001'), order = h.get<Order>('ORDER/ORD-001')
  assert.deepEqual([wallet.available_balance, wallet.frozen_balance], [10000, 0])
  assert.equal(order.status, 'REFUNDED')
  assert.equal(order.refund_reason, 'EXECUTION_FAILED')
  assert.equal(order.escrow_amount, 0)
  await assert.rejects(h.write(contract, actors.service2, 'RecordFailure', failurePayload(2,
    { execution_id: 'EXE-new' })), rejects('CONFLICT'))
  assert.deepEqual(h.get<Wallet>('WALLET/USR-001'), wallet)
})
