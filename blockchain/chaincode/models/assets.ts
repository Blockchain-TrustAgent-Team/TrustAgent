import { Order } from './order'

export interface Agent {
  agent_id: string
  name: string
  org_id: string
  owner_msp: string
  capabilities: string[]
  price: number
  status: 'AVAILABLE' | 'RETIRED'
  retirement_tx_id?: string
  retired_at?: string
}

export interface Stamp { tx_id: string; created_at: string }
export interface ManifestItem { artifact_id: string; version: number; sha256: string }
export interface Evidence extends ManifestItem, Stamp {
  order_id: string
  subtask_id: string
  agent_id: string
  submitter_msp: string
  round: 1 | 2
  kind: string
}
export interface ArtifactBinding {
  artifact_id: string
  order_id: string
  subtask_id: string
  kind: string
  latest_version: number
}
export interface Failure extends Stamp {
  order_id: string
  round: 1 | 2
  subtask_id: string
  attempt: 1 | 2
  execution_id: string
  submitter_msp: string
  error_code: string
}
export interface Delivery {
  artifacts: Record<string, ManifestItem>
  failed_attempts: number[]
}

// 07 保存 Review 时必须保留精确清单，第二轮才能证明哪些旧版本可复用。
export interface ReviewLocator {
  order_id: string
  round: 1 | 2
}
export interface ReviewSnapshot extends ReviewLocator {
  review_policy?: 'MULTI_V1' | 'BUYER_V1'
  review_id: string
  status: 'OPEN' | 'DISPUTED' | 'APPROVED' | 'REJECTED'
  manifest: ManifestItem[]
  artifact_manifest_hash: string
}
export interface RejectionVote {
  decision: 'APPROVE' | 'REJECT'
  rejected_artifact_ids?: string[]
}
export interface Receipt {
  actor_id: string
  owner_msp: string
  operation: string
  request_hash: string
  business_id: string
  tx_id: string
  created_at: string
  result: unknown
}
export interface Action { type: string; order_id?: string; data: unknown }
export interface History extends Stamp { order_id: string; actions: Action[] }
export type RefundReason = NonNullable<Order['refund_reason']>
