import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { digest } from '../common/json'
import { REQUIRED_KINDS } from '../common/validation'
import { evaluateVotes } from '../logic/vote-decision'
import { Review } from '../models/review'
import { Order } from '../models/order'
import { Wallet } from '../models/wallet'
import { actors, complete, evidencePayload, fixture, items, orderPayload, rejects } from './harness'

const supervisor = { actor_id: 'SUPERVISOR-001', msp: 'Org4MSP', org_id: 'ORG-004', role: 'SUPERVISOR' as const }
async function setup() {
  const { h } = await fixture(undefined, false)
  const contract = new TrustAgentContract()
  for (const [id, msp, balance] of [['USR-001','Org1MSP',10000],['ORG-002','Org2MSP',0],['ORG-003','Org3MSP',0]] as const) {
    h.seed(`WALLET/${id}`, { wallet_id: id, owner_id: id, owner_msp: msp, available_balance: balance, frozen_balance: 0 })
  }
  await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload())
  const manifest = await complete(h, contract)
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: actors.reviewer.actor_id, supervisor_id: supervisor.actor_id })
  await h.write(contract, actors.platform, 'StartReview', { order_id: 'ORD-001', review_id: 'REV-001', round: 1, manifest, artifact_manifest_hash: digest(manifest) })
  const vote = { review_id: 'REV-001', round: 1, artifact_manifest_hash: digest(manifest), decision: 'APPROVE' }
  return { h, contract, manifest, vote }
}

test('buyer approval settles once without AI; foreign buyer and early supervisor cannot decide', async () => {
  const { h, contract, vote } = await setup()
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').review_policy, 'BUYER_V1')
  await assert.rejects(h.write(contract, actors.otherBuyer, 'SubmitVote', vote), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, supervisor, 'SubmitVote', vote), rejects('INVALID_STATE'))
  await assert.rejects(h.write(contract, actors.reviewer, 'SubmitVote', { ...vote, score: 95, report_hash: 'a'.repeat(64) }), rejects('FORBIDDEN'))
  const receipt = await h.write(contract, actors.buyer, 'SubmitVote', vote, 'accept')
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'SETTLED')
  assert.equal(h.get<Order>('ORDER/ORD-001').settlement_tx_id, receipt.tx_id)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').votes.length, 1)
  assert.deepEqual([h.get<Wallet>('WALLET/ORG-002').available_balance, h.get<Wallet>('WALLET/ORG-003').available_balance], [300,600])
  await h.write(contract, actors.buyer, 'SubmitVote', vote, 'accept')
  assert.equal(h.get<Wallet>('WALLET/ORG-002').available_balance, 300)
})

for (const decision of ['APPROVE', 'REJECT']) test(`first rejection reworks; second rejection waits for supervisor ${decision}`, async () => {
  const { h, contract, vote } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', { ...vote, decision: 'REJECT' })
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVISING')
  assert.equal(h.get<Wallet>('WALLET/USR-001').frozen_balance, 900)
  const manifest = []
  for (const item of items) for (const kind of REQUIRED_KINDS[item.capability]) {
    const receipt = await h.write(contract, item.org_id === 'ORG-002' ? actors.service2 : actors.service3, 'SubmitEvidence', evidencePayload(item, kind, 2, 2))
    const a = receipt.result as { artifact_id: string; version: number; sha256: string }
    manifest.push({ artifact_id: a.artifact_id, version: a.version, sha256: a.sha256 })
  }
  manifest.sort((a,b) => a.artifact_id.localeCompare(b.artifact_id))
  await h.write(contract, actors.platform, 'StartReview', { order_id: 'ORD-001', review_id: 'REV-002', round: 2, manifest, artifact_manifest_hash: digest(manifest) })
  const second = { review_id: 'REV-002', round: 2, artifact_manifest_hash: digest(manifest), decision: 'REJECT' }
  assert.equal(h.get<Review>('REVIEW/ORD-001/2').review_policy, 'BUYER_V1')
  await h.write(contract, actors.buyer, 'SubmitVote', second)
  assert.equal(h.get<Review>('REVIEW/ORD-001/2').status, 'DISPUTED')
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVIEWING')
  assert.equal(h.get<Wallet>('WALLET/USR-001').frozen_balance, 900)
  const receipt = await h.write(contract, supervisor, 'SubmitVote', { ...second, decision })
  const order = h.get<Order>('ORDER/ORD-001')
  assert.equal(order.status, decision === 'APPROVE' ? 'SETTLED' : 'REFUNDED')
  assert.equal(order.escrow_amount, 0)
  assert.equal(decision === 'APPROVE' ? order.settlement_tx_id : order.refund_tx_id, receipt.tx_id)
  assert.equal(h.get<Wallet>('WALLET/USR-001').available_balance, decision === 'APPROVE' ? 9100 : 10000)
})

test('invalid role, duplicate identity and supervisor-first are rejected in buyer policy', () => {
  const buyer = { round: 2 as const, voter_id: 'buyer', role: 'CLIENT' as const, decision: 'REJECT' as const }
  assert.throws(() => evaluateVotes(2, [{ ...buyer, role: 'AI_REVIEWER' }], 'BUYER_V1'))
  assert.throws(() => evaluateVotes(2, [{ ...buyer, role: 'SUPERVISOR' }], 'BUYER_V1'))
  assert.throws(() => evaluateVotes(2, [buyer, { ...buyer, role: 'SUPERVISOR' }], 'BUYER_V1'))
})
