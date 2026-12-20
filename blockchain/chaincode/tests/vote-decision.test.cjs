const test = require('node:test')
const assert = require('node:assert/strict')
const { evaluateVotes } = require('../dist/logic/vote-decision')

const client = (round, decision) => ({ round, voter_id: 'USR-001', role: 'CLIENT', decision })
const ai = (round, decision) => ({ round, voter_id: 'REVIEWER-001', role: 'AI_REVIEWER', decision })
const supervisor = (round, decision) => ({ round, voter_id: 'SUP-001', role: 'SUPERVISOR', decision })

test('supervisor must arrive after both conflicting primary votes', () => {
  const c = client(1, 'REJECT'), a = ai(1, 'APPROVE'), s = supervisor(1, 'APPROVE')
  for (const votes of [[s, c, a], [c, s, a], [a, s, c]]) {
    assert.throws(() => evaluateVotes(1, votes))
  }
  assert.deepEqual(evaluateVotes(1, [a, c, s]), { status: 'APPROVED', action: 'SETTLE' })
  assert.deepEqual(evaluateVotes(2, [client(2, 'APPROVE'), ai(2, 'APPROVE')]),
    { status: 'APPROVED', action: 'SETTLE' })
  assert.throws(() => evaluateVotes(1, [c, { ...c, voter_id: 'USR-002' }]))
})

test('missing votes keep the review open and funds untouched', () => {
  for (const votes of [[], [client(1, 'APPROVE')], [ai(1, 'REJECT')]]) {
    assert.deepEqual(evaluateVotes(1, votes), { status: 'OPEN', action: 'NONE' })
  }
})

test('two matching approvals settle in either voting order', () => {
  for (const votes of [[client(1, 'APPROVE'), ai(1, 'APPROVE')],
    [ai(1, 'APPROVE'), client(1, 'APPROVE')]]) {
    assert.deepEqual(evaluateVotes(1, votes), { status: 'APPROVED', action: 'SETTLE' })
  }
})

test('first rejection revises and second rejection refunds', () => {
  assert.deepEqual(evaluateVotes(1, [client(1, 'REJECT'), ai(1, 'REJECT')]),
    { status: 'REJECTED', action: 'REVISE' })
  assert.deepEqual(evaluateVotes(2, [client(2, 'REJECT'), ai(2, 'REJECT')]),
    { status: 'REJECTED', action: 'REFUND' })
})

test('disagreement waits for supervisor, then follows majority', () => {
  const split = [client(1, 'APPROVE'), ai(1, 'REJECT')]
  assert.deepEqual(evaluateVotes(1, split), { status: 'DISPUTED', action: 'NONE' })
  assert.deepEqual(evaluateVotes(1, [...split, supervisor(1, 'APPROVE')]),
    { status: 'APPROVED', action: 'SETTLE' })
  assert.deepEqual(evaluateVotes(1, [...split, supervisor(1, 'REJECT')]),
    { status: 'REJECTED', action: 'REVISE' })
  assert.deepEqual(evaluateVotes(2,
    [client(2, 'APPROVE'), ai(2, 'REJECT'), supervisor(2, 'REJECT')]),
    { status: 'REJECTED', action: 'REFUND' })
})

test('duplicate role, duplicate voter and prior-round votes are rejected', () => {
  assert.throws(() => evaluateVotes(1, [client(1, 'APPROVE'), client(1, 'REJECT')]))
  assert.throws(() => evaluateVotes(1,
    [client(1, 'APPROVE'), { ...ai(1, 'APPROVE'), voter_id: 'USR-001' }]))
  assert.throws(() => evaluateVotes(2, [client(1, 'APPROVE'), ai(2, 'APPROVE')]))
})

test('supervisor cannot vote before disagreement or after matching votes', () => {
  assert.throws(() => evaluateVotes(1, [supervisor(1, 'APPROVE')]))
  assert.throws(() => evaluateVotes(1, [client(1, 'APPROVE'), supervisor(1, 'REJECT')]))
  assert.throws(() => evaluateVotes(1,
    [client(1, 'APPROVE'), ai(1, 'APPROVE'), supervisor(1, 'REJECT')]))
})

test('invalid rounds, roles and decisions are rejected', () => {
  assert.throws(() => evaluateVotes(3, []))
  assert.throws(() => evaluateVotes(1, [{ ...client(1, 'APPROVE'), role: 'ORG_SERVICE' }]))
  assert.throws(() => evaluateVotes(1, [client(1, 'MAYBE')]))
})
