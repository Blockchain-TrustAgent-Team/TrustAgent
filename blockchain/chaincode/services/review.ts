import { check } from '../common/errors'
import { readOrder } from '../common/identity'
import { canonical } from '../common/json'
import { LedgerSession } from '../common/ledger'
import { array, fields, hash, id, integer, Payload, text, unique } from '../common/validation'
import { ReviewLocator, ReviewSnapshot } from '../models/assets'
import { Order } from '../models/order'
import { ReviewPort, StartReviewInput, VoteInput } from '../ports/review'
import { normalizeManifest } from './manifest'

export async function resolveReview(s: LedgerSession, review_id: string): Promise<ReviewSnapshot> {
  const locator = await s.must<ReviewLocator>(`REVIEW_ID/${id(review_id)}`)
  check(locator && typeof locator.order_id === 'string' && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(locator.order_id)
    && (locator.round === 1 || locator.round === 2), 'INTEGRATION_ERROR', '验收索引格式错误')
  const review = await s.get<ReviewSnapshot>(`REVIEW/${locator.order_id}/${locator.round}`)
  check(review && review.order_id === locator.order_id && review.round === locator.round
    && review.review_id === review_id, 'INTEGRATION_ERROR', '验收索引与资产不符')
  return review
}

export async function queryReview(s: LedgerSession, p: Payload): Promise<ReviewSnapshot> {
  fields(p, ['review_id'])
  const review = await resolveReview(s, id(p.review_id))
  const order = await s.must<Order>(`ORDER/${review.order_id}`)
  readOrder(s.actor, order)
  return review
}

function reviewRound(value: unknown): 1 | 2 {
  return integer(value, 'round', 1, 2) as 1 | 2
}

export async function openReview(s: LedgerSession, p: Payload, port: ReviewPort): Promise<ReviewSnapshot> {
  fields(p, ['order_id', 'review_id', 'round', 'manifest', 'artifact_manifest_hash'])
  const input: StartReviewInput = {
    order_id: id(p.order_id), review_id: id(p.review_id), round: reviewRound(p.round),
    manifest: normalizeManifest(p.manifest), artifact_manifest_hash: hash(p.artifact_manifest_hash),
  }
  check(!await s.get(`REVIEW_ID/${input.review_id}`) && !await s.get(`REVIEW/${input.order_id}/${input.round}`),
    'CONFLICT', '验收 ID 或订单轮次已被占用')
  // 07 校验完整清单并写入 Review、索引、Order。用同一 session 读取暂存结果。
  const result = await port.startReview(s, input)
  const stored = await resolveReview(s, input.review_id)
  check(stored.order_id === input.order_id && stored.round === input.round
    && stored.artifact_manifest_hash === input.artifact_manifest_hash
    && canonical(stored.manifest) === canonical(input.manifest) && canonical(result) === canonical(stored),
  'INTEGRATION_ERROR', '开启验收返回值与锁定清单不符')
  return stored
}

function voteInput(p: Payload): VoteInput {
  fields(p, ['review_id', 'round', 'artifact_manifest_hash', 'decision'],
    ['comment', 'rejected_artifact_ids', 'score', 'report_hash'])
  check(p.decision === 'APPROVE' || p.decision === 'REJECT', 'INVALID_ARGUMENT', '无效验收意见')
  const input: VoteInput = { review_id: id(p.review_id), round: reviewRound(p.round),
    artifact_manifest_hash: hash(p.artifact_manifest_hash), decision: p.decision }
  if (p.comment !== undefined) input.comment = text(p.comment, 'comment', 262144, true)
  if (p.rejected_artifact_ids !== undefined) {
    check(input.decision === 'REJECT', 'INVALID_ARGUMENT', '仅反对票可标记成果')
    input.rejected_artifact_ids = unique(array(p.rejected_artifact_ids, 'rejected_artifact_ids').map(v => id(v)), '成果 ID')
  }
  if (p.score !== undefined) input.score = integer(p.score, 'score', 0, 100)
  if (p.report_hash !== undefined) input.report_hash = hash(p.report_hash)
  return input
}

export async function castVote(s: LedgerSession, p: Payload, port: ReviewPort): Promise<ReviewSnapshot> {
  const input = voteInput(p)
  const current = await resolveReview(s, input.review_id)
  check(current.round === input.round && current.artifact_manifest_hash === input.artifact_manifest_hash,
    'CONFLICT', '投票轮次或清单摘要不符')
  // 具体授权身份、重复角色、票据及资金终态由 07 核验。
  const result = await port.submitVote(s, input)
  const stored = await resolveReview(s, input.review_id)
  check(stored.round === input.round && stored.artifact_manifest_hash === input.artifact_manifest_hash
    && canonical(result) === canonical(stored), 'INTEGRATION_ERROR', '投票回执与账本验收记录不一致')
  return stored
}
