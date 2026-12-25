import assert from 'node:assert/strict'
import { test } from 'node:test'
import { digest } from '../common/json'
import { caller } from '../common/identity'
import { LedgerSession } from '../common/ledger'
import { Review, ReviewVote } from '../models/review'
import { VoteInput } from '../ports/review'
import { startReview } from '../services/review-start'
import { validateVote } from '../services/review-vote'
import { actors, complete, fixture, rejects, session } from './harness'

async function setup() {
  const { h, contract } = await fixture()
  const manifest = await complete(h, contract)
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: actors.reviewer.actor_id,
    supervisor_id: 'SUPERVISOR-001' })
  const tx = h.begin(actors.platform)
  const s = new LedgerSession(tx.ctx, caller(tx.ctx))
  const review = await startReview(s, { order_id: 'ORD-001', review_id: 'REV-001', round: 1,
    manifest, artifact_manifest_hash: digest(manifest) })
  review.review_policy = 'MULTI_V1' // 旧轮次身份与计票回归
  s.put('REVIEW/ORD-001/1', review)
  await s.flush()
  tx.commit()
  const input: VoteInput = { review_id: review.review_id, round: review.round,
    artifact_manifest_hash: review.artifact_manifest_hash, decision: 'APPROVE' }
  return { h, review, input }
}

test('signed buyer and configured AI produce votes bound to tx and round', async () => {
  const { h, review, input } = await setup()
  const buyerSession = session(h, actors.buyer)
  const buyer = await validateVote(buyerSession, review, input)
  assert.deepEqual(buyer, { round: 1, voter_id: actors.buyer.actor_id,
    tx_id: buyerSession.tx_id, decision: 'APPROVE', role: 'CLIENT' })
  const aiSession = session(h, actors.reviewer)
  const ai = await validateVote(aiSession, review, { ...input, score: 80,
    report_hash: 'a'.repeat(64) })
  assert.equal(ai.role, 'AI_REVIEWER')
  assert.equal(ai.voter_id, actors.reviewer.actor_id)
  assert.equal(ai.tx_id, aiSession.tx_id)
})

test('identity, role and duplicate vote are rejected', async () => {
  const { h, review, input } = await setup()
  await assert.rejects(validateVote(session(h, actors.otherBuyer), review, input), rejects('FORBIDDEN'))
  await assert.rejects(validateVote(session(h, actors.platform), review, input), rejects('FORBIDDEN'))
  const buyer = await validateVote(session(h, actors.buyer), review, input)
  review.votes.push(buyer)
  await assert.rejects(validateVote(session(h, actors.buyer), review, input), rejects('CONFLICT'))
  const sameRole = { ...actors.buyer, actor_id: 'OTHER-CLIENT' }
  const changed = { ...review, authorized_voters: { ...review.authorized_voters,
    CLIENT: { voter_id: sameRole.actor_id, owner_msp: sameRole.msp } } }
  await assert.rejects(validateVote(session(h, sameRole), changed, input), rejects('CONFLICT'))
})

test('stale round, hash and order state are rejected', async () => {
  const { h, review, input } = await setup()
  await assert.rejects(validateVote(session(h, actors.buyer), review, { ...input, round: 2 }), rejects('CONFLICT'))
  await assert.rejects(validateVote(session(h, actors.buyer), review,
    { ...input, artifact_manifest_hash: 'b'.repeat(64) }), rejects('CONFLICT'))
  const order = h.get<Record<string, unknown>>('ORDER/ORD-001')
  h.seed('ORDER/ORD-001', { ...order, status: 'REVISING' })
  await assert.rejects(validateVote(session(h, actors.buyer), review, input), rejects('INVALID_STATE'))
})

test('AI fields and rejected artifact scope are checked', async () => {
  const { h, review, input } = await setup()
  await assert.rejects(validateVote(session(h, actors.reviewer), review, input), rejects('INVALID_ARGUMENT'))
  await assert.rejects(validateVote(session(h, actors.reviewer), review,
    { ...input, score: 101, report_hash: 'a'.repeat(64) }), rejects('INVALID_ARGUMENT'))
  await assert.rejects(validateVote(session(h, actors.buyer), review,
    { ...input, score: 90 }), rejects('INVALID_ARGUMENT'))
  await assert.rejects(validateVote(session(h, actors.buyer), review,
    { ...input, rejected_artifact_ids: [] }), rejects('INVALID_ARGUMENT'))
  for (const ids of [['UNKNOWN'], [review.manifest[0].artifact_id, review.manifest[0].artifact_id]]) {
    await assert.rejects(validateVote(session(h, actors.buyer), review,
      { ...input, decision: 'REJECT', rejected_artifact_ids: ids }), rejects('INVALID_ARGUMENT'))
  }
  const rejected = await validateVote(session(h, actors.buyer), review,
    { ...input, decision: 'REJECT', rejected_artifact_ids: [review.manifest[0].artifact_id] })
  assert.deepEqual(rejected.rejected_artifact_ids, [review.manifest[0].artifact_id])
})

test('supervisor can vote only after split primary votes', async () => {
  const { h, review, input } = await setup()
  const supervisor = { actor_id: 'SUPERVISOR-001', msp: 'Org4MSP', org_id: 'ORG-004', role: 'SUPERVISOR' as const }
  await assert.rejects(validateVote(session(h, supervisor), review, input), rejects('INVALID_STATE'))
  const buyer = await validateVote(session(h, actors.buyer), review, input)
  review.votes.push(buyer)
  const ai = await validateVote(session(h, actors.reviewer), review,
    { ...input, decision: 'REJECT', score: 40, report_hash: 'b'.repeat(64) })
  review.votes.push(ai)
  review.status = 'DISPUTED'
  const vote = await validateVote(session(h, supervisor), review, input)
  assert.equal(vote.role, 'SUPERVISOR')
  assert.equal(vote.voter_id, supervisor.actor_id)
  const completeReview: Review = { ...review, votes: [...review.votes, vote] as ReviewVote[], status: 'APPROVED' }
  await assert.rejects(validateVote(session(h, supervisor), completeReview, input), rejects('INVALID_STATE'))
})
