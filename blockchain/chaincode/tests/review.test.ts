import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { digest } from '../common/json'
import { aggregateDistributions } from '../logic/amounts'
import { History, Receipt, ReviewSnapshot } from '../models/assets'
import { Order } from '../models/order'
import { ReviewPort, StartReviewInput, VoteInput, unavailableReview } from '../ports/review'
import { validateManifest } from '../services/manifest'
import { actors, complete, fixture, items, recordingFinance, rejects } from './harness'

const reviewKey = 'REVIEW/ORD-001/1'
const indexKey = 'REVIEW_ID/REV-001'
const supervisor = { ...actors.reviewer, role: 'SUPERVISOR' as const, actor_id: 'SUP-001' }

// 仅记录委托参数和暂存结果，投票的业务判定由 07 实现。
async function setup() {
  const { h, contract: base } = await fixture()
  const manifest = await complete(h, base)
  const start: StartReviewInput = { order_id: 'ORD-001', review_id: 'REV-001', round: 1,
    manifest, artifact_manifest_hash: digest(manifest) }
  const vote: VoteInput = { review_id: start.review_id, round: 1,
    artifact_manifest_hash: start.artifact_manifest_hash, decision: 'APPROVE', comment: '已核对' }
  let starts = 0
  const voters: string[] = []
  const port: ReviewPort = {
    async startReview(s, input) {
      starts++
      const order = await s.must<Order>('ORDER/ORD-001')
      await validateManifest(s, order, input.manifest, input.artifact_manifest_hash)
      const record = { ...input, status: 'OPEN' as const, votes: [],
        authorized_voters: { CLIENT: { voter_id: order.user_id, owner_msp: 'Org1MSP' } } }
      s.put(reviewKey, record)
      s.put(indexKey, { order_id: input.order_id, round: input.round })
      s.put('ORDER/ORD-001', { ...order, status: 'REVIEWING' })
      s.action('REVIEW_STARTED', { review_id: input.review_id }, input.order_id)
      return record
    },
    async submitVote(s, input) {
      voters.push(s.actor.actor_id)
      const review = await s.must<ReviewSnapshot>(reviewKey)
      const distribution = aggregateDistributions(items)
      const record = { ...review, votes: [{ ...input, voter_id: s.actor.actor_id }], test_distribution: distribution }
      s.put(reviewKey, record)
      s.action('VOTE_SUBMITTED', { review_id: input.review_id }, review.order_id)
      s.action('TEST_DISTRIBUTION', distribution, review.order_id)
      return record
    },
  }
  return { h, port, contract: new TrustAgentContract(recordingFinance, port), start, vote, starts: () => starts, voters }
}

test('StartReview 委托及换键重放只开启一次，使用 review_id 返回完整快照', async () => {
  const { h, contract, start, starts } = await setup()
  const first = await h.write(contract, actors.platform, 'StartReview', start, 'open')
  assert.equal(first.business_id, start.review_id)
  assert.equal(first.request_hash, digest(start))
  assert.deepEqual(first.result, h.get(reviewKey))
  for (const key of ['open', 'open-alias']) {
    assert.deepEqual(await h.write(contract, actors.platform, 'StartReview', start, key), first)
  }
  assert.equal(starts(), 1)
  assert.deepEqual(await h.query(contract, actors.platform, 'GetRequestReceipt',
    { operation: 'StartReview', idempotency_key: 'open-alias' }), first)
  await assert.rejects(h.write(contract, actors.platform, 'StartReview', { ...start, review_id: 'REV-other' }), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.platform, 'StartReview', { ...start, round: 2 }), rejects('CONFLICT'))
})

test('验收和投票在委托前核验签名角色，拒绝请求体自报身份', async () => {
  const { h, contract, start, vote, starts, voters } = await setup()
  await assert.rejects(h.write(contract, actors.buyer, 'StartReview', start), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.platform, 'StartReview', { ...start, authorized_voters: {} }), rejects('INVALID_ARGUMENT'))
  assert.equal(starts(), 0)
  await h.write(contract, actors.platform, 'StartReview', start)
  await assert.rejects(h.write(contract, actors.platform, 'SubmitVote', vote), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.service2, 'SubmitVote', vote), rejects('FORBIDDEN'))
  for (const forged of [{ role: 'CLIENT' }, { voter_id: actors.buyer.actor_id }]) {
    await assert.rejects(h.write(contract, actors.buyer, 'SubmitVote', { ...vote, ...forged }), rejects('INVALID_ARGUMENT'))
  }
  await assert.rejects(h.write(contract, actors.buyer, 'SubmitVote', { ...vote, round: 2 }), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.buyer, 'SubmitVote', { ...vote, artifact_manifest_hash: '0'.repeat(64) }), rejects('CONFLICT'))
  assert.equal(voters.length, 0)
})

test('三个候选角色独立委托，回执、账本及动作可嵌套 07 的无原型字典', async () => {
  const { h, contract, start, vote, voters } = await setup()
  await h.write(contract, actors.platform, 'StartReview', start)
  for (const signer of [actors.buyer, actors.reviewer, supervisor]) {
    const payload = signer.role === 'AI_REVIEWER' ? { ...vote, score: 90, report_hash: '1'.repeat(64) } : vote
    const tx = h.begin(signer)
    const receipt = JSON.parse(await contract.SubmitVote(tx.ctx, JSON.stringify(payload), 'vote')) as Receipt
    tx.commit()
    assert.equal(receipt.business_id, start.review_id)
    assert.deepEqual(receipt.result, h.get(reviewKey))
    assert.equal(tx.events.length, 1)
    const history = h.get<History>(`HISTORY/ORD-001/${tx.tx_id}`)
    assert.deepEqual(history.actions.map(a => a.type), ['VOTE_SUBMITTED', 'TEST_DISTRIBUTION'])
    assert.deepEqual(history.actions[1].data, { 'ORG-002': 300, 'ORG-003': 600 })
    for (const key of ['vote', 'alias']) {
      const replay = h.begin(signer)
      assert.deepEqual(JSON.parse(await contract.SubmitVote(replay.ctx, JSON.stringify(payload), key)), receipt)
      assert.equal(replay.events.length, 0)
      replay.commit()
    }
    await assert.rejects(h.write(contract, signer, 'SubmitVote', { ...payload, decision: 'REJECT' }), rejects('CONFLICT'))
  }
  assert.deepEqual(voters, [actors.buyer.actor_id, actors.reviewer.actor_id, supervisor.actor_id])
})

test('GetReview 按订单授权，重启后也可读取完整资产和原票回执', async () => {
  const { h, contract, start, vote } = await setup()
  await h.write(contract, actors.platform, 'StartReview', start)
  const receipt = await h.write(contract, actors.buyer, 'SubmitVote', vote, 'voted')
  const fresh = new TrustAgentContract()
  const query = { review_id: start.review_id }
  assert.deepEqual(await h.query(fresh, actors.buyer, 'GetReview', query), receipt.result)
  await assert.rejects(h.query(fresh, actors.otherBuyer, 'GetReview', query), rejects('FORBIDDEN'))
  assert.deepEqual(await h.write(fresh, actors.buyer, 'SubmitVote', vote, 'voted'), receipt)
  assert.deepEqual(await h.write(fresh, actors.buyer, 'SubmitVote', vote, 'late-alias'), receipt)
})

test('缺失索引与损坏索引返回不同错误，投票不转向其他轮或其他订单', async () => {
  const { h, contract, start, vote, voters } = await setup()
  const query = { review_id: start.review_id }
  await assert.rejects(h.query(contract, actors.buyer, 'GetReview', query), rejects('NOT_FOUND'))
  await h.write(contract, actors.platform, 'StartReview', start)
  for (const locator of [{ order_id: 'ORD-001', round: 2 }, { order_id: 'ORD-other', round: 1 },
    { order_id: 'invalid/order', round: 1 }, { order_id: 'ORD-001', round: 3 }]) {
    h.seed(indexKey, locator)
    await assert.rejects(h.query(contract, actors.buyer, 'GetReview', query), rejects('INTEGRATION_ERROR'))
    await assert.rejects(h.write(contract, actors.buyer, 'SubmitVote', vote), rejects('INTEGRATION_ERROR'))
  }
  h.seed(indexKey, { order_id: 'ORD-001', round: 1 })
  h.seed(reviewKey, { ...h.get<ReviewSnapshot>(reviewKey), review_id: 'REV-other' })
  await assert.rejects(h.query(contract, actors.buyer, 'GetReview', query), rejects('INTEGRATION_ERROR'))
  assert.equal(voters.length, 0)
})

test('未接入验收端口时返回依赖错误，不产生回执', async () => {
  const { h, contract, start, vote } = await setup()
  const missing = new TrustAgentContract(recordingFinance, unavailableReview)
  const before = h.snapshot()
  await assert.rejects(h.write(missing, actors.platform, 'StartReview', start, 'open'), rejects('DEPENDENCY_UNAVAILABLE'))
  assert.equal(h.snapshot(), before)
  await h.write(contract, actors.platform, 'StartReview', start, 'open')
  const opened = h.snapshot()
  await assert.rejects(h.write(missing, actors.buyer, 'SubmitVote', vote, 'vote'), rejects('DEPENDENCY_UNAVAILABLE'))
  assert.equal(h.snapshot(), opened)
})

test('验收和末票委托暂存多项动作后失败，不写资产、事件或回执', async () => {
  const { h, contract, port, start, vote } = await setup()
  const broken = new TrustAgentContract(recordingFinance, {
    async startReview(s, input) {
      await port.startReview(s, input)
      throw new Error('review adapter failure')
    },
    async submitVote(s, input) {
      await port.submitVote(s, input)
      throw new Error('vote adapter failure')
    },
  })
  const checkFailure = async (op: 'StartReview' | 'SubmitVote', input: StartReviewInput | VoteInput) => {
    const tx = h.begin(op === 'StartReview' ? actors.platform : actors.buyer)
    await assert.rejects(broken[op](tx.ctx, JSON.stringify(input), 'retry-key'), /adapter failure/)
    assert.equal(tx.writes.size, 0)
    assert.equal(tx.events.length, 0)
  }
  await checkFailure('StartReview', start)
  await h.write(contract, actors.platform, 'StartReview', start, 'retry-key')
  await checkFailure('SubmitVote', vote)
  await h.write(contract, actors.buyer, 'SubmitVote', vote, 'retry-key')
})

test('并发的同一票只有一个有效提交，回查仍返回获胜交易', async () => {
  const { h, contract, start, vote } = await setup()
  await h.write(contract, actors.platform, 'StartReview', start)
  const first = h.begin(actors.buyer), second = h.begin(actors.buyer)
  await contract.SubmitVote(first.ctx, JSON.stringify(vote), 'first')
  await contract.SubmitVote(second.ctx, JSON.stringify(vote), 'second')
  first.commit()
  assert.throws(() => second.commit(), /MVCC_READ_CONFLICT/)
  const replay = await h.write(contract, actors.buyer, 'SubmitVote', vote, 'second')
  assert.equal(replay.tx_id, first.tx_id)
})
