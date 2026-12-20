const test = require('node:test')
const assert = require('node:assert/strict')
const { toDistributions } = require('../dist/logic/distributions')

test('distributions use stable ID order and match the settlement example', () => {
  const source = { 'ORG-003': 600, 'ORG-002': 300 }
  assert.deepEqual(toDistributions(source, 900), [
    { org_id: 'ORG-002', amount: 300 }, { org_id: 'ORG-003', amount: 600 },
  ])
  assert.deepEqual(Object.keys(source), ['ORG-003', 'ORG-002'])
})

test('distribution conversion rejects malformed amounts and mismatched totals', () => {
  for (const value of [-1, 1.5, Infinity, Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => toDistributions({ ORG: value }, value))
  }
  assert.throws(() => toDistributions({ A: Number.MAX_SAFE_INTEGER, B: 1 }, Number.MAX_SAFE_INTEGER))
  assert.throws(() => toDistributions({ A: 300 }, 900))
  assert.throws(() => toDistributions({ '': 900 }, 900))
  assert.throws(() => toDistributions({}, 0))
})
