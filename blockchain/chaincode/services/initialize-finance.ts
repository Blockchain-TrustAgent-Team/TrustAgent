import { check } from '../common/errors'
import { LedgerSession } from '../common/ledger'
import { id } from '../common/validation'
import { Wallet } from '../models/wallet'

export interface ReviewAuthorities {
  ai_reviewer_id: string
  supervisor_id: string
}

/** 仅由后续受限初始化入口调用。重复调用不改余额或授权身份。 */
export async function initializeFinance(s: LedgerSession, authorities: ReviewAuthorities): Promise<void> {
  check(s.actor.role === 'INITIALIZER' && s.actor.msp === 'Org4MSP',
    'FORBIDDEN', '仅受限初始化身份可执行')
  const ai_reviewer_id = id(authorities.ai_reviewer_id, 'ai_reviewer_id')
  const supervisor_id = id(authorities.supervisor_id, 'supervisor_id')
  check(ai_reviewer_id !== supervisor_id, 'INVALID_ARGUMENT', '评审与监督须使用不同身份')
  if (await s.get('FINANCE_INITIALIZED')) return
  const wallets: Wallet[] = [
    { wallet_id: 'USR-001', owner_id: 'USR-001', owner_msp: 'Org1MSP', available_balance: 10000, frozen_balance: 0 },
    { wallet_id: 'USR-002', owner_id: 'USR-002', owner_msp: 'Org1MSP', available_balance: 10000, frozen_balance: 0 },
    { wallet_id: 'ORG-002', owner_id: 'ORG-002', owner_msp: 'Org2MSP', available_balance: 0, frozen_balance: 0 },
    { wallet_id: 'ORG-003', owner_id: 'ORG-003', owner_msp: 'Org3MSP', available_balance: 0, frozen_balance: 0 },
  ]
  for (const wallet of wallets) check(!await s.get(`WALLET/${wallet.wallet_id}`),
    'CONFLICT', '演示钱包已存在，初始化不会覆盖余额')
  for (const wallet of wallets) s.put(`WALLET/${wallet.wallet_id}`, wallet)
  s.put('REVIEW_AUTHORITIES', { ai_reviewer_id, supervisor_id })
  s.put('FINANCE_INITIALIZED', { tx_id: s.tx_id })
}
