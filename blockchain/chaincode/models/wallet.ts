export interface Balances {
  available_balance: number
  frozen_balance: number
}

export interface Wallet extends Balances {
  wallet_id: string
  owner_id: string
  owner_msp: string
}
