import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { digest } from '../common/json'
import { Evidence } from '../models/assets'
import { Order } from '../models/order'
import { Review } from '../models/review'
import { Wallet } from '../models/wallet'
import { ReviewPort, VoteInput } from '../ports/review'
import { finance } from '../services/finance'
import { startReview } from '../services/review-start'
import { submitVote } from '../services/review-submit'
import { actors, complete, fixture, items, orderPayload, rejects } from './harness'

async function setup() {
  const { h, contract: base } = await fixture(finance, false)
  h.seed('WALLET/USR-001', { wallet_id: 'USR-001', owner_id: 'USR-001',
    owner_msp: 'Org1MSP', available_balance: 10000, frozen_balance: 0 } satisfies Wallet)
  await h.write(base, actors.buyer, 'CreateOrderAndEscrow', orderPayload())
  const manifest = await complete(h, base)
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: actors.reviewer.actor_id,
    supervisor_id: 'SUPERVISOR-001' })
  const port: ReviewPort = { startReview, submitVote }
  const contract = new TrustAgentContract(finance, port)
  await h.write(contract, actors.platform, 'StartReview', { order_id: 'ORD-001',
    review_id: 'REV-001', round: 1, manifest, artifact_manifest_hash: digest(manifest) })
  // 升级前已开启的轮次继续保留旧规则，用于兼容性回归。
  h.seed('REVIEW/ORD-001/1', { ...h.get<Review>('REVIEW/ORD-001/1'), review_policy: 'MULTI_V1' })
  const vote: VoteInput = { review_id: 'REV-001', round: 1,
    artifact_manifest_hash: digest(manifest), decision: 'REJECT' }
  return { h, contract, vote, manifest }
}

test('two rejections revise affected subtask and dependent work without moving funds', async () => {
  const { h, contract, vote, manifest } = await setup()
  const target = manifest.find(entry => h.get<Evidence>(
    `EVIDENCE/ORD-001/${entry.artifact_id}/${entry.version}`).subtask_id === 'SUB-003')!
  const walletBefore = h.get<Wallet>('WALLET/USR-001')
  const startTxId = h.get<Review>('REVIEW/ORD-001/1').start_tx_id
  const first = await h.write(contract, actors.buyer, 'SubmitVote',
    { ...vote, rejected_artifact_ids: [target.artifact_id] })
  assert.equal((first.result as Review).status, 'OPEN')
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVIEWING')
  const second = await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 30, report_hash: 'a'.repeat(64) })
  const review = h.get<Review>('REVIEW/ORD-001/1')
  const order = h.get<Order>('ORDER/ORD-001')
  assert.equal(review.status, 'REJECTED')
  assert.equal(review.votes.length, 2)
  assert.equal(review.votes[1].tx_id, second.tx_id)
  assert.equal(review.start_tx_id, startTxId)
  assert.deepEqual(review.manifest, manifest)
  assert.equal(order.status, 'REVISING')
  assert.equal(order.current_round, 2)
  assert.deepEqual(order.redo_subtask_ids, ['SUB-003', 'SUB-005'])
  assert.equal(order.escrow_amount, 900)
  assert.deepEqual(h.get<Wallet>('WALLET/USR-001'), walletBefore)
  assert.equal(h.state.has('REVIEW/ORD-001/2'), false)
  const replay = await h.write(contract, actors.buyer, 'SubmitVote',
    { ...vote, rejected_artifact_ids: [target.artifact_id] }, 'another-key')
  assert.deepEqual(replay, first)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').votes.length, 2)
})

test('rejection without marked artifacts revises every purchased item', async () => {
  const { h, contract, vote } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', vote)
  await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 20, report_hash: 'b'.repeat(64) })
  assert.deepEqual(h.get<Order>('ORDER/ORD-001').redo_subtask_ids,
    items.map(item => item.subtask_id))
})

test('split vote waits for supervisor; supervisor rejection triggers revision', async () => {
  const { h, contract, vote } = await setup()
  const supervisor = { actor_id: 'SUPERVISOR-001', msp: 'Org4MSP',
    org_id: 'ORG-004', role: 'SUPERVISOR' as const }
  await h.write(contract, actors.buyer, 'SubmitVote', { ...vote, decision: 'APPROVE' })
  await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 25, report_hash: 'c'.repeat(64) })
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').status, 'DISPUTED')
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVIEWING')
  await h.write(contract, supervisor, 'SubmitVote', vote)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').status, 'REJECTED')
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVISING')
})

test('missing locked evidence aborts final revision vote without state changes', async () => {
  const { h, contract, vote, manifest } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', vote)
  const key = `EVIDENCE/ORD-001/${manifest[0].artifact_id}/${manifest[0].version}`
  h.state.delete(key)
  const before = h.snapshot()
  await assert.rejects(h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 20, report_hash: 'd'.repeat(64) }), rejects('NOT_FOUND'))
  assert.equal(h.snapshot(), before)
})
