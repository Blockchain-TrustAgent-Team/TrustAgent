import { check } from '../common/errors'
import { LedgerSession } from '../common/ledger'
import { id } from '../common/validation'
import { Order } from '../models/order'
import { Review } from '../models/review'
import { StartReviewInput } from '../ports/review'
import { validateManifest } from './manifest'

interface ReviewAuthorities {
  ai_reviewer_id: string
  supervisor_id: string
}

/** 使用 06 的清单校验，在同一交易暂存验收、索引及订单状态。 */
export async function startReview(s: LedgerSession, input: StartReviewInput): Promise<Review> {
  check(s.actor.role === 'PLATFORM_SERVICE' && s.actor.msp === 'Org1MSP',
    'FORBIDDEN', '仅平台调度身份可开启验收')
  check(!await s.get(`REVIEW_ID/${input.review_id}`)
    && !await s.get(`REVIEW/${input.order_id}/${input.round}`),
  'CONFLICT', '验收编号或订单轮次已存在')
  const order = await s.must<Order>(`ORDER/${input.order_id}`)
  const validated = await validateManifest(s, order, input.manifest, input.artifact_manifest_hash)
  check(order.current_round === input.round, 'INVALID_STATE', '验收轮次与订单不符')
  const authorities = await s.must<ReviewAuthorities>('REVIEW_AUTHORITIES')
  const ai_reviewer_id = id(authorities.ai_reviewer_id, 'ai_reviewer_id')
  const supervisor_id = id(authorities.supervisor_id, 'supervisor_id')
  check(ai_reviewer_id !== supervisor_id, 'INTEGRATION_ERROR', '评审与监督身份配置重复')
  const policy = input.round === 1 ? 'BUYER_V1'
    : (await s.must<Review>(`REVIEW/${order.order_id}/1`)).review_policy ?? 'MULTI_V1'
  const review: Review = {
    review_id: input.review_id, order_id: order.order_id, round: input.round,
    manifest: validated.manifest, artifact_manifest_hash: validated.artifact_manifest_hash,
    status: 'OPEN', start_tx_id: s.tx_id, review_policy: policy,
    authorized_voters: {
      CLIENT: { voter_id: order.user_id, owner_msp: 'Org1MSP' },
      AI_REVIEWER: { voter_id: ai_reviewer_id, owner_msp: 'Org4MSP' },
      SUPERVISOR: { voter_id: supervisor_id, owner_msp: 'Org4MSP' },
    },
    votes: [],
  }
  s.put(`REVIEW/${order.order_id}/${input.round}`, review)
  s.put(`REVIEW_ID/${input.review_id}`, { order_id: order.order_id, round: input.round })
  s.put(`ORDER/${order.order_id}`, { ...order, status: 'REVIEWING' })
  s.action('REVIEW_STARTED', { review_id: input.review_id, round: input.round,
    artifact_manifest_hash: input.artifact_manifest_hash }, order.order_id)
  return review
}
