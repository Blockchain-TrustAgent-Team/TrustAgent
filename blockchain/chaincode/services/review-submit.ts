import { check, ChaincodeError } from '../common/errors'
import { digest } from '../common/json'
import { LedgerSession } from '../common/ledger'
import { Evidence } from '../models/assets'
import { Order } from '../models/order'
import { Review } from '../models/review'
import { evaluateVotes } from '../logic/vote-decision'
import { VoteInput } from '../ports/review'
import { computeRedoSubtasks } from './manifest'
import { validateVote } from './review-vote'

async function lockedEvidence(s: LedgerSession, review: Review, order: Order): Promise<Evidence[]> {
  check(digest(review.manifest) === review.artifact_manifest_hash,
    'INTEGRATION_ERROR', '锁定清单摘要不符')
  const evidence: Evidence[] = []
  for (const item of review.manifest) {
    const record = await s.must<Evidence>(`EVIDENCE/${order.order_id}/${item.artifact_id}/${item.version}`)
    check(record.order_id === order.order_id && record.artifact_id === item.artifact_id
      && record.version === item.version && record.sha256 === item.sha256
      && order.items.some(part => part.subtask_id === record.subtask_id),
    'INTEGRATION_ERROR', '锁定清单与存证不符')
    evidence.push(record)
  }
  return evidence
}

/** 保存进行中的投票；首轮拒绝时推进订单至免费返工。资金终态留给同一端口的后续接入。 */
export async function submitVote(s: LedgerSession, input: VoteInput): Promise<Review> {
  const locator = await s.must<{ order_id: string; round: 1 | 2 }>(`REVIEW_ID/${input.review_id}`)
  const review = await s.must<Review>(`REVIEW/${locator.order_id}/${locator.round}`)
  check(review.review_id === input.review_id && review.order_id === locator.order_id
    && review.round === locator.round, 'INTEGRATION_ERROR', '验收索引与资产不符')
  const vote = await validateVote(s, review, input)
  const votes = [...review.votes, vote]
  const outcome = evaluateVotes(review.round, votes)
  if (outcome.action === 'SETTLE' || outcome.action === 'REFUND') {
    throw new ChaincodeError('DEPENDENCY_UNAVAILABLE', '验收资金终态尚未接入')
  }
  const updated: Review = { ...review, votes, status: outcome.status }
  if (outcome.action === 'REVISE') {
    const order = await s.must<Order>(`ORDER/${review.order_id}`)
    check(review.round === 1 && order.current_round === 1 && order.status === 'REVIEWING'
      && order.escrow_amount === order.total_amount && order.total_amount > 0,
    'INVALID_STATE', '订单不满足首轮返工条件')
    const evidence = await lockedEvidence(s, review, order)
    const redo_subtask_ids = computeRedoSubtasks(order, evidence, votes)
    check(redo_subtask_ids.length > 0, 'INTEGRATION_ERROR', '返工范围为空')
    s.put(`ORDER/${order.order_id}`, { ...order, status: 'REVISING',
      current_round: 2, redo_subtask_ids })
    s.action('REVIEW_REVISION_REQUESTED', { review_id: review.review_id,
      redo_subtask_ids }, order.order_id)
  }
  s.put(`REVIEW/${review.order_id}/${review.round}`, updated)
  s.action('REVIEW_VOTE_CAST', { review_id: review.review_id, round: review.round,
    voter_id: vote.voter_id, role: vote.role, decision: vote.decision,
    status: outcome.status }, review.order_id)
  return updated
}
