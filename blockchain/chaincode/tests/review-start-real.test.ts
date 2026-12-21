import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { digest } from '../common/json'
import { REQUIRED_KINDS } from '../common/validation'
import { Review } from '../models/review'
import { Order } from '../models/order'
import { ReviewPort } from '../ports/review'
import { startReview } from '../services/review-start'
import { actors, complete, evidencePayload, fixture, items, recordingFinance, rejects } from './harness'

async function setup() {
  const { h, contract: base } = await fixture()
  const manifest = await complete(h, base)
  const input = { order_id: 'ORD-001', review_id: 'REV-001', round: 1 as const,
    manifest, artifact_manifest_hash: digest(manifest) }
  const port: ReviewPort = { startReview, async submitVote() { throw new Error('投票尚未接入') } }
  return { h, contract: new TrustAgentContract(recordingFinance, port), input }
}

test('StartReview atomically locks manifest, voters, index, order and original tx', async () => {
  const { h, contract, input } = await setup()
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: 'SVC-AI-REVIEWER', supervisor_id: 'USR-005' })
  const receipt = await h.write(contract, actors.platform, 'StartReview', input, 'open-review')
  const review = h.get<Review>('REVIEW/ORD-001/1')
  assert.equal(review.start_tx_id, receipt.tx_id)
  assert.deepEqual(review.manifest, input.manifest)
  assert.deepEqual(review.authorized_voters, {
    CLIENT: { voter_id: 'USR-001', owner_msp: 'Org1MSP' },
    AI_REVIEWER: { voter_id: 'SVC-AI-REVIEWER', owner_msp: 'Org4MSP' },
    SUPERVISOR: { voter_id: 'USR-005', owner_msp: 'Org4MSP' },
  })
  assert.deepEqual(review.votes, [])
  assert.deepEqual(h.get('REVIEW_ID/REV-001'), { order_id: 'ORD-001', round: 1 })
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVIEWING')
  assert.deepEqual((await h.write(contract, actors.platform, 'StartReview', input, 'open-review')).result, review)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').start_tx_id, receipt.tx_id)
})

test('missing authority or invalid manifest leaves order and review unchanged', async () => {
  const { h, contract, input } = await setup()
  const before = h.snapshot()
  await assert.rejects(h.write(contract, actors.platform, 'StartReview', input), rejects('NOT_FOUND'))
  assert.equal(h.snapshot(), before)
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: 'SVC-AI-REVIEWER', supervisor_id: 'USR-005' })
  const current = h.snapshot()
  await assert.rejects(h.write(contract, actors.platform, 'StartReview', {
    ...input, manifest: input.manifest.slice(1), artifact_manifest_hash: digest(input.manifest.slice(1)),
  }))
  assert.equal(h.snapshot(), current)
  await assert.rejects(h.write(contract, actors.buyer, 'StartReview', input), rejects('FORBIDDEN'))
})

test('second round keeps untouched versions and locks upgraded redo evidence', async () => {
  const { h, contract, input } = await setup()
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: 'SVC-AI-REVIEWER', supervisor_id: 'USR-005' })
  await h.write(contract, actors.platform, 'StartReview', input)
  h.seed('REVIEW/ORD-001/1', { ...h.get<Review>('REVIEW/ORD-001/1'), status: 'REJECTED' })
  h.seed('ORDER/ORD-001', { ...h.get<Order>('ORDER/ORD-001'), status: 'REVISING',
    current_round: 2, redo_subtask_ids: ['SUB-003', 'SUB-005'] })
  const manifest = structuredClone(input.manifest)
  for (const item of [items[2], items[4]]) {
    for (const kind of REQUIRED_KINDS[item.capability]) {
      const receipt = await h.write(contract, actors.service3, 'SubmitEvidence', evidencePayload(item, kind, 2, 2))
      const evidence = receipt.result as { artifact_id: string; version: number; sha256: string }
      const index = manifest.findIndex(entry => entry.artifact_id === evidence.artifact_id)
      assert.ok(index >= 0)
      manifest[index] = { artifact_id: evidence.artifact_id, version: evidence.version, sha256: evidence.sha256 }
    }
  }
  const second = { ...input, review_id: 'REV-002', round: 2 as const, manifest,
    artifact_manifest_hash: digest(manifest) }
  await h.write(contract, actors.platform, 'StartReview', second)
  assert.equal(h.get<Review>('REVIEW/ORD-001/2').manifest.filter(e => e.version === 1).length,
    input.manifest.length - REQUIRED_KINDS[items[2].capability].length - REQUIRED_KINDS[items[4].capability].length)
  assert.equal(h.get<Order>('ORDER/ORD-001').status, 'REVIEWING')
})
