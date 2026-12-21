import assert from 'node:assert/strict'
import { test } from 'node:test'
import { LedgerSession } from '../common/ledger'
import { TrustAgentContract } from '../contracts/trustagent'
import { Wallet } from '../models/wallet'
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

test('offline InitializeFinance requires initializer certificate and preserves original configuration', async () => {
  const h = new Harness(), contract = new TrustAgentContract()
  const initializer = { ...actors.reviewer, actor_id: 'INIT-001', role: 'INITIALIZER' as const }
  const payload = { ai_reviewer_id: 'AI-001', supervisor_id: 'SUP-001' }
  const before = h.snapshot()
  await assert.rejects(h.write(contract, actors.platform, 'InitializeFinance', payload), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.reviewer, 'InitializeFinance', payload), rejects('FORBIDDEN'))
  assert.equal(h.snapshot(), before)
  const first = await h.write(contract, initializer, 'InitializeFinance', payload, 'init')
  assert.equal(first.business_id, 'FINANCE_INITIALIZED')
  assert.deepEqual(first.result, { initialized: { tx_id: first.tx_id }, authorized_voters: payload })
  assert.deepEqual([h.get<Wallet>('WALLET/USR-001').available_balance,
    h.get<Wallet>('WALLET/USR-002').available_balance,
    h.get<Wallet>('WALLET/ORG-002').available_balance,
    h.get<Wallet>('WALLET/ORG-003').available_balance], [10000, 10000, 0, 0])
  h.seed('WALLET/USR-001', { ...h.get<Wallet>('WALLET/USR-001'),
    available_balance: 9100, frozen_balance: 900 })
  assert.deepEqual(await h.write(contract, initializer, 'InitializeFinance', payload, 'new-key'), first)
  await assert.rejects(h.write(contract, initializer, 'InitializeFinance',
    { ...payload, supervisor_id: 'SUP-002' }, 'changed'), rejects('CONFLICT'))
  const replacement = { ...initializer, actor_id: 'INIT-002' }
  const second = await h.write(contract, replacement, 'InitializeFinance', payload, 'init-again')
  assert.equal((second.result as { initialized: { tx_id: string } }).initialized.tx_id, first.tx_id)
  assert.equal(h.get<Wallet>('WALLET/USR-001').available_balance, 9100)
  assert.equal(h.get<Wallet>('WALLET/USR-001').frozen_balance, 900)
  await assert.rejects(h.write(contract, replacement, 'InitializeFinance',
    { ...payload, ai_reviewer_id: 'AI-002' }, 'changed'), rejects('CONFLICT'))
})

test('initialization rejects malformed parameters and preexisting wallet without partial writes', async () => {
  const h = new Harness(), contract = new TrustAgentContract()
  const initializer = { ...actors.reviewer, actor_id: 'INIT-001', role: 'INITIALIZER' as const }
  const payload = { ai_reviewer_id: 'AI-001', supervisor_id: 'SUP-001' }
  await assert.rejects(h.write(contract, initializer, 'InitializeFinance',
    { ...payload, role: 'INITIALIZER' }), rejects('INVALID_ARGUMENT'))
  h.seed('WALLET/USR-001', { wallet_id: 'USR-001' })
  const before = h.snapshot()
  await assert.rejects(h.write(contract, initializer, 'InitializeFinance', payload), rejects('CONFLICT'))
  assert.equal(h.snapshot(), before)
  assert.equal(h.state.has('FINANCE_INITIALIZED'), false)
})
