import { LedgerSession } from '../common/ledger'
import { ChaincodeError } from '../common/errors'
import { ManifestItem, ReviewSnapshot } from '../models/assets'

export interface StartReviewInput {
  order_id: string
  review_id: string
  round: 1 | 2
  manifest: ManifestItem[]
  artifact_manifest_hash: string
}

export interface VoteInput {
  review_id: string
  round: 1 | 2
  artifact_manifest_hash: string
  decision: 'APPROVE' | 'REJECT'
  comment?: string
  rejected_artifact_ids?: string[]
  score?: number
  report_hash?: string
}

// 07 返回完整 Review，统一回执与查询保留其扩展字段。
export interface ReviewPort {
  startReview(session: LedgerSession, input: StartReviewInput): Promise<ReviewSnapshot>
  submitVote(session: LedgerSession, input: VoteInput): Promise<ReviewSnapshot>
}

async function unavailable(): Promise<never> {
  throw new ChaincodeError('DEPENDENCY_UNAVAILABLE', '07 验收模块尚未接入')
}
export const unavailableReview: ReviewPort = { startReview: unavailable, submitVote: unavailable }
