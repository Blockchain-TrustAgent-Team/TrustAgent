import { check } from '../common/errors'
import { LedgerSession } from '../common/ledger'
import { Order } from '../models/order'
import { Review, ReviewVote } from '../models/review'
import { VoteRole, evaluateVotes } from '../logic/vote-decision'
import { VoteInput } from '../ports/review'

/** 为当前签名交易生成票据，调用方在同一交易中保存票据和状态。 */
export async function validateVote(s: LedgerSession, review: Review, input: VoteInput): Promise<ReviewVote> {
  check(review.review_id === input.review_id && review.round === input.round
    && review.artifact_manifest_hash === input.artifact_manifest_hash,
  'CONFLICT', '投票轮次或清单摘要不符')
  check(review.status === 'OPEN' || review.status === 'DISPUTED',
    'INVALID_STATE', '验收已结束')
  const order = await s.must<Order>(`ORDER/${review.order_id}`)
  check(order.status === 'REVIEWING' && order.current_round === review.round,
    'INVALID_STATE', '订单不处于当前轮次验收')

  const role = s.actor.role
  check(review.review_policy !== 'BUYER_V1' || role !== 'AI_REVIEWER',
    'FORBIDDEN', 'AI 仅提供参考意见，不参与本轮投票')
  check(role === 'CLIENT' || role === 'AI_REVIEWER' || role === 'SUPERVISOR',
    'FORBIDDEN', '当前签名角色无权投票')
  const allowed = review.authorized_voters[role as VoteRole]
  check(allowed && allowed.voter_id === s.actor.actor_id && allowed.owner_msp === s.actor.msp,
    'FORBIDDEN', '签名身份不在本轮授权投票人中')
  check(!review.votes.some(v => v.voter_id === s.actor.actor_id || v.role === role),
    'CONFLICT', '本轮身份或角色已经投票')
  const outcome = evaluateVotes(review.round, review.votes, review.review_policy)
  check(outcome.status === review.status, 'INTEGRATION_ERROR', '验收状态与投票记录不符')
  check(outcome.action === 'NONE', 'INVALID_STATE', '本轮投票已经完成')
  if (role === 'SUPERVISOR') {
    check(review.status === 'DISPUTED', 'INVALID_STATE', '仅争议状态允许监督员裁决')
  } else {
    check(review.status === 'OPEN', 'INVALID_STATE', '主投票阶段已经结束')
  }

  check(input.decision === 'APPROVE' || input.decision === 'REJECT',
    'INVALID_ARGUMENT', '无效验收意见')
  if (input.decision === 'APPROVE') {
    check(input.rejected_artifact_ids === undefined,
      'INVALID_ARGUMENT', '赞成票不能标记返工成果')
  } else if (input.rejected_artifact_ids !== undefined) {
    const manifestIds = new Set(review.manifest.map(item => item.artifact_id))
    check(Array.isArray(input.rejected_artifact_ids)
      && input.rejected_artifact_ids.every(id => typeof id === 'string' && manifestIds.has(id))
      && new Set(input.rejected_artifact_ids).size === input.rejected_artifact_ids.length,
    'INVALID_ARGUMENT', '返工成果必须是本轮清单内不重复的成果 ID')
  }
  if (role === 'AI_REVIEWER') {
    check(Number.isSafeInteger(input.score) && input.score! >= 0 && input.score! <= 100
      && typeof input.report_hash === 'string' && /^[a-f0-9]{64}$/.test(input.report_hash),
    'INVALID_ARGUMENT', 'AI 票须包含有效分数和报告摘要')
  } else {
    check(input.score === undefined && input.report_hash === undefined,
      'INVALID_ARGUMENT', '非 AI 票不能包含分数或报告摘要')
  }

  const base = { round: review.round, voter_id: s.actor.actor_id, tx_id: s.tx_id,
    ...(input.comment === undefined ? {} : { comment: input.comment }) }
  const choice = input.decision === 'APPROVE'
    ? { decision: 'APPROVE' as const }
    : { decision: 'REJECT' as const,
      ...(input.rejected_artifact_ids === undefined ? {} : { rejected_artifact_ids: input.rejected_artifact_ids }) }
  return role === 'AI_REVIEWER'
    ? { ...base, ...choice, role, score: input.score!, report_hash: input.report_hash! }
    : { ...base, ...choice, role }
}
