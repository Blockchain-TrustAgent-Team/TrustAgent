const test = require('node:test')
const assert = require('node:assert/strict')
const { evaluateVotes } = require('../dist/logic/vote-decision')
const { prepareEscrow, prepareSettlement, prepareRefund } = require('../dist/logic/amounts')

test('waiting and revision retain escrow, second round settles or refunds once', () => {
  for (const decision of ['APPROVE', 'REJECT']) {
    const items = [{ org_id: 'ORG-002', price: 300 }, { org_id: 'ORG-003', price: 600 }]
    let buyer = prepareEscrow({ available_balance: 10000, frozen_balance: 0 }, items, 900).buyer
    const order = { status: 'REVIEWING', items, total_amount: 900, escrow_amount: 900 }
    const votes = (round, a, b) => [
      { round, voter_id: 'USR-001', role: 'CLIENT', decision: a },
      { round, voter_id: 'AI-001', role: 'AI_REVIEWER', decision: b },
    ]
    assert.equal(evaluateVotes(1, []).action, 'NONE')
    assert.equal(evaluateVotes(1, votes(1, 'APPROVE', 'REJECT')).action, 'NONE')
    assert.equal(evaluateVotes(1, votes(1, 'REJECT', 'REJECT')).action, 'REVISE')
    assert.deepEqual(buyer, { available_balance: 9100, frozen_balance: 900 })
    const outcome = evaluateVotes(2, votes(2, decision, decision))
    if (outcome.action === 'SETTLE') {
      const result = prepareSettlement(order, buyer, {
        'ORG-002': { available_balance: 0, frozen_balance: 0 },
        'ORG-003': { available_balance: 0, frozen_balance: 0 },
      })
      buyer = result.buyer
      assert.equal(result.providers['ORG-002'].available_balance, 300)
      assert.equal(result.providers['ORG-003'].available_balance, 600)
      order.status = 'SETTLED'
    } else {
      assert.equal(outcome.action, 'REFUND')
      buyer = prepareRefund(order, buyer).buyer
      assert.equal(buyer.available_balance, 10000)
      order.status = 'REFUNDED'
    }
    order.escrow_amount = 0
    assert.equal(buyer.frozen_balance, 0)
    assert.throws(() => prepareRefund(order, buyer))
  }
})

test('execution failure and rejected review refund the same full amount', () => {
  for (const status of ['ESCROWED', 'REVISING', 'REVIEWING']) {
    const order = { status, total_amount: 900, escrow_amount: 900, items: [{ price: 900 }] }
    assert.deepEqual(prepareRefund(order, { available_balance: 9100, frozen_balance: 900 }),
      { buyer: { available_balance: 10000, frozen_balance: 0 }, escrow_amount: 0 })
  }
})
