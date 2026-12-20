export interface Distribution {
  org_id: string
  amount: number
}

export interface Settlement {
  settlement_id: string
  order_id: string
  review_id: string
  total_amount: number
  distributions: Distribution[]
  settlement_tx_id: string
  status: 'SETTLED'
}
