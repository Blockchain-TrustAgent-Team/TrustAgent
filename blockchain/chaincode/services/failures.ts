import { LedgerSession } from '../common/ledger'
import { check } from '../common/errors'
import { fields, id, integer, Payload, text } from '../common/validation'
import { Failure } from '../models/assets'
import { Order } from '../models/order'
import { FinancePort } from '../ports/finance'
import { delivered, deliveryKey, executionItem, getDelivery } from './execution'

export async function recordFailure(s: LedgerSession, p: Payload, funds: FinancePort): Promise<Failure> {
  fields(p, ['order_id', 'round', 'subtask_id', 'attempt', 'execution_id', 'error_code'])
  const order_id = id(p.order_id), subtask_id = id(p.subtask_id), execution_id = id(p.execution_id)
  const round = integer(p.round, 'round', 1, 2) as 1 | 2
  const attempt = integer(p.attempt, 'attempt', 1, 2) as 1 | 2
  const error_code = text(p.error_code, 'error_code', 64)
  check(/^[A-Z][A-Z0-9_]*$/.test(error_code) && !/(TIMEOUT|UNKNOWN|PENDING|UNAVAILABLE)/.test(error_code),
    'INVALID_ARGUMENT', '只接受已确认执行失败，超时、未决和不可用不能计为失败')
  const order = await s.must<Order>(`ORDER/${order_id}`)
  const item = executionItem(s, order, subtask_id, round)
  const delivery = await getDelivery(s, order_id, round, subtask_id)
  check(!delivered(item, delivery), 'INVALID_STATE', '该子任务已经完成交付')
  const prefix = `FAILURE/${order_id}/${round}/${subtask_id}`
  check(!await s.get(`${prefix}/${attempt}`), 'CONFLICT', '该次失败已经记录')
  check(!await s.get(`FAILURE_EXECUTION/${execution_id}`), 'CONFLICT', '执行编号已用于失败记录')
  if (attempt === 2) {
    const first = await s.must<Failure>(`${prefix}/1`)
    check(first.execution_id !== execution_id && delivery.failed_attempts.includes(1),
      'CONFLICT', '第二次失败需要第一次记录和新的执行编号')
  } else check(delivery.failed_attempts.length === 0, 'CONFLICT', '失败次数不一致')
  const failure: Failure = { order_id, subtask_id, execution_id, round, attempt, error_code,
    submitter_msp: s.actor.msp, tx_id: s.tx_id, created_at: s.created_at }
  delivery.failed_attempts.push(attempt)
  s.put(`${prefix}/${attempt}`, failure)
  s.put(`FAILURE_EXECUTION/${execution_id}`, { order_id, round, subtask_id, attempt })
  s.put(deliveryKey(order_id, round, subtask_id), delivery)
  s.action('EXECUTION_FAILURE_RECORDED', failure, order_id)
  if (attempt === 2) {
    const total = order.total_amount
    await funds.refund(s, order, 'EXECUTION_FAILED')
    check(order.total_amount === total && order.status === 'REFUNDED' && order.escrow_amount === 0
      && order.refund_reason === 'EXECUTION_FAILED' && order.refund_tx_id === s.tx_id
      && !order.settlement_tx_id, 'INTEGRATION_ERROR', '07 退款接口没有满足订单后置条件')
    s.put(`ORDER/${order_id}`, order)
    s.action('ORDER_REFUNDED', { total_amount: total, refund_reason: order.refund_reason, refund_tx_id: s.tx_id }, order_id)
  }
  return failure
}
