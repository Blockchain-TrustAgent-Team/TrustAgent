import { check, ChaincodeError } from '../common/errors'
import { LedgerSession } from '../common/ledger'
import { prepareSettlement } from '../logic/amounts'
import { toDistributions } from '../logic/distributions'
import { Order } from '../models/order'
import { Review } from '../models/review'
import { Settlement } from '../models/settlement'
import { Wallet } from '../models/wallet'

export async function settleReview(s: LedgerSession, order: Order, review: Review): Promise<Settlement> {
  check(order.status === 'REVIEWING' && order.current_round === review.round
    && order.order_id === review.order_id && !order.settlement_tx_id && !order.refund_tx_id,
  'INVALID_STATE', '订单不满足验收结算条件')
  check(!await s.get(`SETTLEMENT/${order.order_id}`), 'CONFLICT', '订单已存在结算记录')
  const buyer = await s.must<Wallet>(`WALLET/${order.user_id}`)
  check(buyer.wallet_id === order.user_id && buyer.owner_id === order.user_id
    && buyer.owner_msp === 'Org1MSP', 'INTEGRATION_ERROR', '买家钱包归属不符')
  const orgIds = [...new Set(order.items.map(item => item.org_id))].sort()
  const providers: Record<string, Wallet> = Object.create(null)
  for (const orgId of orgIds) {
    const wallet = await s.must<Wallet>(`WALLET/${orgId}`)
    check(wallet.wallet_id === orgId && wallet.owner_id === orgId
      && ((orgId === 'ORG-002' && wallet.owner_msp === 'Org2MSP')
        || (orgId === 'ORG-003' && wallet.owner_msp === 'Org3MSP')),
    'INTEGRATION_ERROR', '服务组织钱包归属不符')
    providers[orgId] = wallet
  }
  let result: ReturnType<typeof prepareSettlement>
  let distributions: Settlement['distributions']
  try {
    result = prepareSettlement(order, buyer, providers)
    distributions = toDistributions(result.distributions, order.total_amount)
  } catch {
    throw new ChaincodeError('INVALID_STATE', '托管金额、账户余额或分账金额无效')
  }
  const settlement: Settlement = {
    // 一个订单最多结算一次，复用其全局唯一 ID；跨组展示格式仍待确认。
    settlement_id: order.order_id, order_id: order.order_id, review_id: review.review_id,
    total_amount: order.total_amount, distributions,
    settlement_tx_id: s.tx_id, status: 'SETTLED',
  }
  s.put(`WALLET/${order.user_id}`, { ...buyer, ...result.buyer })
  for (const orgId of orgIds) s.put(`WALLET/${orgId}`, { ...providers[orgId], ...result.providers[orgId] })
  s.put(`SETTLEMENT/${order.order_id}`, settlement)
  s.put(`ORDER/${order.order_id}`, { ...order, status: 'SETTLED', escrow_amount: 0,
    settlement_tx_id: s.tx_id })
  s.action('ORDER_SETTLED', { settlement_id: settlement.settlement_id,
    review_id: review.review_id, distributions, settlement_tx_id: s.tx_id }, order.order_id)
  return settlement
}
