import { check, ChaincodeError } from '../common/errors'
import { LedgerSession } from '../common/ledger'
import { prepareEscrow, prepareRefund } from '../logic/amounts'
import { RefundReason } from '../models/assets'
import { Order } from '../models/order'
import { Wallet } from '../models/wallet'
import { FinancePort } from '../ports/finance'

const buyerWalletKey = (user_id: string) => `WALLET/${user_id}`

async function buyerWallet(s: LedgerSession, order: Order): Promise<Wallet> {
  const wallet = await s.must<Wallet>(buyerWalletKey(order.user_id))
  check(wallet.wallet_id === order.user_id && wallet.owner_id === order.user_id
    && wallet.owner_msp === 'Org1MSP', 'INTEGRATION_ERROR', '买家钱包归属与订单不符')
  return wallet
}

export const finance: FinancePort = {
  async escrow(s, order) {
    check(s.actor.role === 'CLIENT' && s.actor.actor_id === order.user_id && s.actor.msp === 'Org1MSP',
      'FORBIDDEN', '仅买家本人可托管订单')
    check(order.status === 'ESCROWED' && order.escrow_amount === 0 && !order.escrow_tx_id,
      'INVALID_STATE', '订单已托管或状态不符')
    check(order.total_amount > 0, 'INVALID_ARGUMENT', '零总价订单的结算规则尚未确定')
    const wallet = await buyerWallet(s, order)
    let result: ReturnType<typeof prepareEscrow>
    try { result = prepareEscrow(wallet, order.items, order.total_amount) }
    catch (error) {
      throw new ChaincodeError(error instanceof Error && error.message === 'insufficient balance'
        ? 'INVALID_STATE' : 'INVALID_ARGUMENT', '积分不足或订单金额无效')
    }
    s.put(buyerWalletKey(order.user_id), { ...wallet, ...result.buyer })
    order.escrow_amount = result.escrow_amount
    order.escrow_tx_id = s.tx_id
  },
  async refund(s, order, reason: RefundReason) {
    check(reason === 'EXECUTION_FAILED' || reason === 'REVIEW_REJECTED', 'INVALID_ARGUMENT', '退款原因无效')
    check(!order.refund_tx_id && !order.settlement_tx_id, 'INVALID_STATE', '订单资金已处理')
    const wallet = await buyerWallet(s, order)
    let result: ReturnType<typeof prepareRefund>
    try { result = prepareRefund(order, wallet) }
    catch { throw new ChaincodeError('INVALID_STATE', '订单托管或冻结余额不符') }
    s.put(buyerWalletKey(order.user_id), { ...wallet, ...result.buyer })
    order.status = 'REFUNDED'
    order.escrow_amount = 0
    order.refund_reason = reason
    order.refund_tx_id = s.tx_id
  },
}
