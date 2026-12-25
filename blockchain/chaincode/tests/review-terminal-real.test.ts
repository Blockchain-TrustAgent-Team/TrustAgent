import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { digest } from '../common/json'
import { REQUIRED_KINDS } from '../common/validation'
import { Evidence, History } from '../models/assets'
import { Order } from '../models/order'
import { Review } from '../models/review'
import { Settlement } from '../models/settlement'
import { Wallet } from '../models/wallet'
import { VoteInput } from '../ports/review'
import { finance } from '../services/finance'
import { actors, complete, evidencePayload, fixture, items, orderPayload, rejects } from './harness'

async function setup() {
  const { h } = await fixture(finance, false)
  const base = new TrustAgentContract()
  for (const [owner, msp, available] of [
    ['USR-001', 'Org1MSP', 10000], ['ORG-002', 'Org2MSP', 0], ['ORG-003', 'Org3MSP', 0],
  ] as const) h.seed(`WALLET/${owner}`, { wallet_id: owner, owner_id: owner,
    owner_msp: msp, available_balance: available, frozen_balance: 0 } satisfies Wallet)
  await h.write(base, actors.buyer, 'CreateOrderAndEscrow', orderPayload())
  const manifest = await complete(h, base)
  h.seed('REVIEW_AUTHORITIES', { ai_reviewer_id: actors.reviewer.actor_id,
    supervisor_id: 'SUPERVISOR-001' })
  const contract = new TrustAgentContract()
  await h.write(contract, actors.platform, 'StartReview', { order_id: 'ORD-001',
    review_id: 'REV-001', round: 1, manifest, artifact_manifest_hash: digest(manifest) })
  // 升级前已开启的轮次继续保留旧规则，用于兼容性回归。
  h.seed('REVIEW/ORD-001/1', { ...h.get<Review>('REVIEW/ORD-001/1'), review_policy: 'MULTI_V1' })
  const vote: VoteInput = { review_id: 'REV-001', round: 1,
    artifact_manifest_hash: digest(manifest), decision: 'APPROVE' }
  return { h, contract, manifest, vote }
}

test('two approvals settle locked 900 as 300/600 in the final vote transaction', async () => {
  const { h, contract, vote } = await setup()
  await assert.rejects(h.query(contract, actors.buyer, 'GetSettlement',
    { order_id: 'ORD-001' }), rejects('NOT_FOUND'))
  const startTx = h.get<Review>('REVIEW/ORD-001/1').start_tx_id
  await h.write(contract, actors.buyer, 'SubmitVote', vote)
  const last = await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 90, report_hash: 'a'.repeat(64) })
  const order = h.get<Order>('ORDER/ORD-001')
  const review = h.get<Review>('REVIEW/ORD-001/1')
  const settlement = h.get<Settlement>('SETTLEMENT/ORD-001')
  assert.equal(review.status, 'APPROVED')
  assert.equal(review.start_tx_id, startTx)
  assert.equal(review.votes[1].tx_id, last.tx_id)
  assert.equal(order.status, 'SETTLED')
  assert.equal(order.escrow_amount, 0)
  assert.equal(order.settlement_tx_id, last.tx_id)
  assert.deepEqual(settlement, { settlement_id: 'ORD-001', order_id: 'ORD-001',
    review_id: 'REV-001', total_amount: 900,
    distributions: [{ org_id: 'ORG-002', amount: 300 }, { org_id: 'ORG-003', amount: 600 }],
    settlement_tx_id: last.tx_id, status: 'SETTLED' })
  assert.deepEqual([h.get<Wallet>('WALLET/USR-001').available_balance,
    h.get<Wallet>('WALLET/USR-001').frozen_balance,
    h.get<Wallet>('WALLET/ORG-002').available_balance,
    h.get<Wallet>('WALLET/ORG-003').available_balance], [9100, 0, 300, 600])
  assert.deepEqual(h.get<History>(`HISTORY/ORD-001/${last.tx_id}`).actions.map(a => a.type),
    ['ORDER_SETTLED', 'REVIEW_VOTE_CAST'])
  assert.deepEqual(await h.query(contract, actors.buyer, 'GetSettlement',
    { order_id: 'ORD-001' }), settlement)
  await assert.rejects(h.query(contract, actors.otherBuyer, 'GetSettlement',
    { order_id: 'ORD-001' }), rejects('FORBIDDEN'))
  const replay = await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 90, report_hash: 'a'.repeat(64) }, 'new-key')
  assert.deepEqual(replay, last)
  await assert.rejects(h.write(contract, actors.buyer, 'SubmitVote',
    { ...vote, decision: 'REJECT' }), rejects('CONFLICT'))
  assert.equal(h.get<Settlement>('SETTLEMENT/ORD-001').settlement_tx_id, last.tx_id)
  assert.equal(h.get<Wallet>('WALLET/ORG-002').available_balance, 300)
})

test('missing provider wallet aborts final vote, settlement and all balance changes', async () => {
  const { h, contract, vote } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', vote)
  h.state.delete('WALLET/ORG-003')
  const before = h.snapshot()
  await assert.rejects(h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, score: 90, report_hash: 'b'.repeat(64) }), rejects('NOT_FOUND'))
  assert.equal(h.snapshot(), before)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').votes.length, 1)
  assert.equal(h.state.has('SETTLEMENT/ORD-001'), false)
})

test('second round rejection refunds full escrow in its final vote transaction', async () => {
  const { h, contract, manifest, vote } = await setup()
  const rejectedId = manifest.find(entry => h.get<Evidence>(
    `EVIDENCE/ORD-001/${entry.artifact_id}/${entry.version}`).subtask_id === 'SUB-003')!.artifact_id
  await h.write(contract, actors.buyer, 'SubmitVote',
    { ...vote, decision: 'REJECT', rejected_artifact_ids: [rejectedId] })
  await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...vote, decision: 'REJECT', score: 20, report_hash: 'c'.repeat(64) })
  assert.deepEqual(h.get<Order>('ORDER/ORD-001').redo_subtask_ids, ['SUB-003', 'SUB-005'])
  const secondManifest = structuredClone(manifest)
  for (const item of [items[2], items[4]]) {
    for (const kind of REQUIRED_KINDS[item.capability]) {
      const receipt = await h.write(contract, actors.service3, 'SubmitEvidence',
        evidencePayload(item, kind, 2, 2))
      const evidence = receipt.result as Evidence
      const index = secondManifest.findIndex(entry => entry.artifact_id === evidence.artifact_id)
      secondManifest[index] = { artifact_id: evidence.artifact_id,
        version: evidence.version, sha256: evidence.sha256 }
    }
  }
  await h.write(contract, actors.platform, 'StartReview', { order_id: 'ORD-001',
    review_id: 'REV-002', round: 2, manifest: secondManifest,
    artifact_manifest_hash: digest(secondManifest) })
  const secondVote: VoteInput = { review_id: 'REV-002', round: 2,
    artifact_manifest_hash: digest(secondManifest), decision: 'REJECT' }
  await h.write(contract, actors.buyer, 'SubmitVote', secondVote)
  const last = await h.write(contract, actors.reviewer, 'SubmitVote',
    { ...secondVote, score: 10, report_hash: 'd'.repeat(64) })
  const order = h.get<Order>('ORDER/ORD-001')
  assert.equal(h.get<Review>('REVIEW/ORD-001/2').status, 'REJECTED')
  assert.equal(order.status, 'REFUNDED')
  assert.equal(order.refund_reason, 'REVIEW_REJECTED')
  assert.equal(order.refund_tx_id, last.tx_id)
  assert.equal(order.escrow_amount, 0)
  assert.deepEqual([h.get<Wallet>('WALLET/USR-001').available_balance,
    h.get<Wallet>('WALLET/USR-001').frozen_balance], [10000, 0])
  assert.equal(h.get<Wallet>('WALLET/ORG-002').available_balance, 0)
  assert.equal(h.get<Wallet>('WALLET/ORG-003').available_balance, 0)
  assert.equal(h.state.has('SETTLEMENT/ORD-001'), false)
  assert.deepEqual(h.get<History>(`HISTORY/ORD-001/${last.tx_id}`).actions.map(a => a.type),
    ['ORDER_REFUNDED', 'REVIEW_VOTE_CAST'])
})

test('terminal replay returns original receipt; changed request and new vote cannot move funds', async () => {
  const { h, contract, vote } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', vote, 'buyer-vote')
  const aiVote = { ...vote, score: 95, report_hash: 'e'.repeat(64) }
  const last = await h.write(contract, actors.reviewer, 'SubmitVote', aiVote, 'ai-vote')
  const order = h.get<Order>('ORDER/ORD-001')
  const buyer = h.get<Wallet>('WALLET/USR-001')
  const provider = h.get<Wallet>('WALLET/ORG-002')
  assert.deepEqual(await h.write(new TrustAgentContract(), actors.reviewer,
    'SubmitVote', aiVote, 'ai-vote'), last)
  assert.deepEqual(await h.write(new TrustAgentContract(), actors.reviewer,
    'SubmitVote', aiVote, 'ai-vote-alias'), last)
  await assert.rejects(h.write(contract, actors.reviewer, 'SubmitVote',
    { ...aiVote, score: 94 }, 'ai-vote'), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.reviewer, 'SubmitVote',
    { ...aiVote, score: 94 }, 'another-alias'), rejects('CONFLICT'))
  const supervisor = { actor_id: 'SUPERVISOR-001', msp: 'Org4MSP',
    org_id: 'ORG-004', role: 'SUPERVISOR' as const }
  await assert.rejects(h.write(contract, supervisor, 'SubmitVote', vote), rejects('INVALID_STATE'))
  assert.deepEqual(h.get<Order>('ORDER/ORD-001'), order)
  assert.deepEqual(h.get<Wallet>('WALLET/USR-001'), buyer)
  assert.deepEqual(h.get<Wallet>('WALLET/ORG-002'), provider)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').votes.length, 2)
  assert.equal(h.get<Settlement>('SETTLEMENT/ORD-001').settlement_tx_id, last.tx_id)
})

test('concurrent final votes simulate one valid commit and recover the winning receipt', async () => {
  const { h, contract, vote } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', vote)
  const aiVote = { ...vote, score: 88, report_hash: 'f'.repeat(64) }
  const first = h.begin(actors.reviewer), second = h.begin(actors.reviewer)
  const winner = JSON.parse(await contract.SubmitVote(first.ctx, JSON.stringify(aiVote), 'first'))
  await contract.SubmitVote(second.ctx, JSON.stringify(aiVote), 'second')
  first.commit()
  assert.throws(() => second.commit(), /MVCC_READ_CONFLICT/)
  const recovered = await h.write(new TrustAgentContract(), actors.reviewer,
    'SubmitVote', aiVote, 'second')
  assert.deepEqual(recovered, winner)
  assert.equal(h.get<Review>('REVIEW/ORD-001/1').votes.length, 2)
  assert.equal(h.get<Settlement>('SETTLEMENT/ORD-001').settlement_tx_id, first.tx_id)
  assert.deepEqual([h.get<Wallet>('WALLET/ORG-002').available_balance,
    h.get<Wallet>('WALLET/ORG-003').available_balance], [300, 600])
})

test('interrupted final write leaves no committed assets and can be retried', async () => {
  const { h, contract, vote } = await setup()
  await h.write(contract, actors.buyer, 'SubmitVote', vote)
  const aiVote = { ...vote, score: 87, report_hash: '1'.repeat(64) }
  const before = h.snapshot()
  const tx = h.begin(actors.reviewer)
  const originalPut = tx.ctx.stub.putState.bind(tx.ctx.stub)
  let writes = 0
  tx.ctx.stub.putState = async (key: string, value: Uint8Array) => {
    if (++writes === 3) throw new Error('simulated write failure')
    return originalPut(key, value)
  }
  await assert.rejects(contract.SubmitVote(tx.ctx, JSON.stringify(aiVote), 'final'),
    /simulated write failure/)
  assert.equal(tx.writes.size, 2)
  assert.equal(h.snapshot(), before)
  assert.equal(h.state.has('SETTLEMENT/ORD-001'), false)
  const retry = await h.write(contract, actors.reviewer, 'SubmitVote', aiVote, 'final')
  assert.notEqual(retry.tx_id, tx.tx_id)
  assert.equal(h.get<Settlement>('SETTLEMENT/ORD-001').settlement_tx_id, retry.tx_id)
  assert.deepEqual([h.get<Wallet>('WALLET/ORG-002').available_balance,
    h.get<Wallet>('WALLET/ORG-003').available_balance], [300, 600])
})
