import { LedgerSession } from '../common/ledger'
import { check } from '../common/errors'
import { Delivery } from '../models/assets'
import { Order, OrderItem } from '../models/order'
import { REQUIRED_KINDS } from '../common/validation'

export function executionItem(s: LedgerSession, order: Order, subtask_id: string, round: number): OrderItem {
  const item = order.items.find(i => i.subtask_id === subtask_id)
  check(item && item.org_id === s.actor.org_id, 'FORBIDDEN', '子任务不属于签名组织')
  check(order.status === 'ESCROWED' || order.status === 'REVISING', 'INVALID_STATE', '订单不能接收执行结果')
  check(order.escrow_amount === order.total_amount, 'INVALID_STATE', '订单托管不完整')
  check(order.current_round === round && (round === 1 ? order.status === 'ESCROWED'
    : order.status === 'REVISING' && order.redo_subtask_ids.includes(subtask_id)),
  'INVALID_STATE', '执行轮次或重做范围不符')
  return item
}
export function deliveryKey(order_id: string, round: number, subtask_id: string): string {
  return `DELIVERY/${order_id}/${round}/${subtask_id}`
}
export async function getDelivery(s: LedgerSession, order_id: string, round: number, subtask_id: string): Promise<Delivery> {
  return await s.get<Delivery>(deliveryKey(order_id, round, subtask_id)) ?? { artifacts: {}, failed_attempts: [] }
}
export function delivered(item: OrderItem, delivery: Delivery): boolean {
  return REQUIRED_KINDS[item.capability].every(kind => Object.hasOwn(delivery.artifacts, kind))
}
