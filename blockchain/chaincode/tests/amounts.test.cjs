const test = require('node:test')
const assert = require('node:assert/strict')
const {
  assertAmount, sumOrderItems, aggregateDistributions,
  prepareEscrow, prepareSettlement, prepareRefund,
} = require('../dist/logic/amounts')

const items = [
  { org_id: 'ORG-002', price: 100 },
  { org_id: 'ORG-002', price: 200 },
  { org_id: 'ORG-003', price: 150 },
  { org_id: 'ORG-003', price: 200 },
  { org_id: 'ORG-003', price: 250 },
]
const initial = { available_balance: 10000, frozen_balance: 0 }
const providers = {
  'ORG-002': { available_balance: 0, frozen_balance: 0 },
  'ORG-003': { available_balance: 0, frozen_balance: 0 },
}
const order = { status: 'REVIEWING', total_amount: 900, escrow_amount: 900, items }

test('locked prices total 900 and aggregate to 300/600', () => {
  assert.equal(sumOrderItems(items), 900)
  assert.deepEqual({ ...aggregateDistributions(items) }, { 'ORG-002': 300, 'ORG-003': 600 })
})

test('escrow, settlement and refund conserve available plus frozen funds', () => {
  const escrow = prepareEscrow(initial, items, 900)
  assert.deepEqual(escrow, {
    buyer: { available_balance: 9100, frozen_balance: 900 }, escrow_amount: 900,
  })
  const settled = prepareSettlement(order, escrow.buyer, providers)
  assert.deepEqual(settled.buyer, { available_balance: 9100, frozen_balance: 0 })
  assert.equal(settled.providers['ORG-002'].available_balance, 300)
  assert.equal(settled.providers['ORG-003'].available_balance, 600)
  assert.equal(settled.escrow_amount, 0)
  const refunded = prepareRefund(order, escrow.buyer)
  assert.deepEqual(refunded.buyer, initial)
  assert.equal(refunded.escrow_amount, 0)
  assert.deepEqual(initial, { available_balance: 10000, frozen_balance: 0 })
  assert.deepEqual(providers['ORG-002'], { available_balance: 0, frozen_balance: 0 })
})

test('a 700 order without insight pays 300/400', () => {
  const selected = items.filter((_, index) => index !== 3)
  const escrow = prepareEscrow(initial, selected, 700)
  const result = prepareSettlement(
    { status: 'REVIEWING', total_amount: 700, escrow_amount: 700, items: selected },
    escrow.buyer, providers,
  )
  assert.equal(result.providers['ORG-002'].available_balance, 300)
  assert.equal(result.providers['ORG-003'].available_balance, 400)
})

test('another order remains frozen when one order refunds', () => {
  const first = prepareEscrow(initial, items, 900)
  const second = prepareEscrow(first.buyer, items, 900)
  assert.deepEqual(prepareRefund(order, second.buyer).buyer,
    { available_balance: 9100, frozen_balance: 900 })
})

test('invalid values, overflow, insufficient balance and mismatched totals fail', () => {
  for (const value of [-1, 1.5, Number.MAX_SAFE_INTEGER + 1, Infinity, NaN]) {
    assert.throws(() => assertAmount(value))
  }
  assert.throws(() => sumOrderItems([{ price: Number.MAX_SAFE_INTEGER }, { price: 1 }]))
  assert.throws(() => prepareEscrow(initial, items, 899))
  assert.throws(() => prepareEscrow({ available_balance: 899, frozen_balance: 0 }, items, 900))
  assert.throws(() => prepareSettlement({ ...order, escrow_amount: 899 },
    { available_balance: 9100, frozen_balance: 900 }, providers))
  assert.throws(() => prepareSettlement(order,
    { available_balance: 9100, frozen_balance: 900 }, {}))
})

test('terminal orders and zero escrow reject a second funds transfer', () => {
  const funded = { available_balance: 9100, frozen_balance: 900 }
  for (const status of ['SETTLED', 'REFUNDED']) {
    assert.throws(() => prepareSettlement({ ...order, status }, funded, providers))
    assert.throws(() => prepareRefund({ ...order, status }, funded))
  }
  assert.throws(() => prepareSettlement({ ...order, escrow_amount: 0 }, funded, providers))
  assert.throws(() => prepareRefund({ ...order, escrow_amount: 0 }, funded))
})
