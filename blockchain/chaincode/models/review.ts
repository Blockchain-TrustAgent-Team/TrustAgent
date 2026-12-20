import type { ManifestItem, ReviewSnapshot } from './assets'
import type { VoteRole } from '../logic/vote-decision'

export interface AuthorizedVoter {
  voter_id: string
  owner_msp: string
}

interface VoteBase {
  round: 1 | 2
  voter_id: string
  tx_id: string
  comment?: string
}

type VoteChoice =
  | { decision: 'APPROVE'; rejected_artifact_ids?: never }
  | { decision: 'REJECT'; rejected_artifact_ids?: string[] }

type VoterDetails =
  | { role: 'AI_REVIEWER'; score: number; report_hash: string }
  | { role: 'CLIENT' | 'SUPERVISOR'; score?: never; report_hash?: never }

/** 按交易提交顺序保存，每票绑定当前轮次和原始投票交易号。 */
export type ReviewVote = VoteBase & VoteChoice & VoterDetails

/** 扩展 06 的查询快照，保留完整清单和首次开启交易号。 */
export interface Review extends ReviewSnapshot {
  manifest: ManifestItem[]
  start_tx_id: string
  authorized_voters: Record<VoteRole, AuthorizedVoter>
  votes: ReviewVote[]
}

