const test = require('node:test')
const assert = require('node:assert/strict')
const { prepareEscrow, prepareSettlement, prepareRefund } = require('../dist/logic/amounts')
const items = [{ org_id: 'ORG-002', price: 300 }, { org_id: 'ORG-003', price: 600 }]
const order = { status: 'REVIEWING', total_amount: 900, escrow_amount: 900, items }
const wallet = (available_balance, frozen_balance = 0) => ({ available_balance, frozen_balance })

test('failed operations preserve all caller objects', () => {
  const buyer = wallet(9100, 899)
  const providers = { 'ORG-002': wallet(0), 'ORG-003': wallet(Number.MAX_SAFE_INTEGER) }
  const before = structuredClone({ buyer, providers, order })
  assert.throws(() => prepareRefund(order, buyer))
  assert.throws(() => prepareSettlement(order, wallet(9100, 900), providers))
  assert.throws(() => prepareEscrow(wallet(10000, Number.MAX_SAFE_INTEGER), items, 900))
  assert.throws(() => prepareRefund(order, wallet(Number.MAX_SAFE_INTEGER, 900)))
  assert.deepEqual({ buyer, providers, order }, before)
})

test('two orders settle and refund independently with total funds 20000', () => {
  let buyer = wallet(9000), otherBuyer = wallet(10000)
  let providers = { 'ORG-002': wallet(400), 'ORG-003': wallet(600) }
  const check = () => assert.equal([buyer, otherBuyer, ...Object.values(providers)]
    .reduce((sum, w) => sum + w.available_balance + w.frozen_balance, 0), 20000)
  check()
  buyer = prepareEscrow(buyer, items, 900).buyer; check()
  buyer = prepareEscrow(buyer, items, 900).buyer; check()
  const result = prepareSettlement(order, buyer, providers)
  buyer = result.buyer; providers = result.providers; check()
  assert.equal(buyer.frozen_balance, 900)
  assert.equal(providers['ORG-002'].available_balance, 700)
  assert.equal(providers['ORG-003'].available_balance, 1200)
  buyer = prepareRefund(order, buyer).buyer; check()
  assert.deepEqual(buyer, wallet(8100))
})

test('zero amount reproduces the pending policy inconsistency', () => {
  const zeroItems = [{ org_id: 'ORG-002', price: 0 }]
  const frozen = prepareEscrow(wallet(10000), zeroItems, 0)
  assert.deepEqual(frozen.buyer, wallet(10000))
  const zeroOrder = { status: 'REVIEWING', total_amount: 0, escrow_amount: 0, items: zeroItems }
  assert.throws(() => prepareRefund(zeroOrder, frozen.buyer))
  assert.throws(() => prepareSettlement(zeroOrder, frozen.buyer, { 'ORG-002': wallet(0) }))
})
