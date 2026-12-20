export type OrderStatus = 'ESCROWED' | 'REVIEWING' | 'REVISING' | 'SETTLED' | 'REFUNDED'

export interface OrderItem {
  subtask_id: string
  agent_id: string
  org_id: string
  price: number
  capability: string
  dependencies: string[]
}

export interface Order {
  order_id: string
  task_id: string
  task_revision: number
  user_id: string
  plan_id: string
  requirements_hash: string
  plan_hash: string
  input_hashes: string[]
  total_amount: number
  escrow_amount: number
  escrow_tx_id: string
  status: OrderStatus
  items: OrderItem[]
  current_round: 1 | 2
  redo_subtask_ids: string[]
  settlement_tx_id?: string
  refund_reason?: 'EXECUTION_FAILED' | 'REVIEW_REJECTED'
  refund_tx_id?: string
}
