import assert from 'node:assert/strict'
import { test } from 'node:test'
import { LedgerSession } from '../common/ledger'
import { initializeFinance } from '../services/initialize-finance'
import { actors, Harness, rejects } from './harness'

test('restricted initialization creates four wallets once and preserves later balances', async () => {
  const h = new Harness(), initializer = { ...actors.reviewer, actor_id: 'SVC-INITIALIZER', role: 'INITIALIZER' as const }
  const before = h.snapshot()
  const invalid = h.begin(actors.platform)
  await assert.rejects(initializeFinance(new LedgerSession(invalid.ctx, actors.platform),
    { ai_reviewer_id: 'AI-001', supervisor_id: 'SUP-001' }), rejects('FORBIDDEN'))
  assert.equal(h.snapshot(), before)
  const tx = h.begin(initializer), session = new LedgerSession(tx.ctx, initializer)
  await initializeFinance(session, { ai_reviewer_id: 'AI-001', supervisor_id: 'SUP-001' })
  await session.flush(); tx.commit()
  assert.equal(h.get<{ available_balance: number }>('WALLET/USR-001').available_balance, 10000)
  assert.equal(h.get<{ available_balance: number }>('WALLET/ORG-002').available_balance, 0)
  h.seed('WALLET/USR-001', { ...h.get<Record<string, unknown>>('WALLET/USR-001'), available_balance: 9100, frozen_balance: 900 })
  const retry = h.begin(initializer), same = new LedgerSession(retry.ctx, initializer)
  await initializeFinance(same, { ai_reviewer_id: 'AI-001', supervisor_id: 'SUP-001' })
  await same.flush(); retry.commit()
  assert.equal(h.get<{ available_balance: number }>('WALLET/USR-001').available_balance, 9100)
})
