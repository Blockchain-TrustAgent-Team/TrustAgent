import { LedgerSession } from '../common/ledger'
import { check } from '../common/errors'
import { digest } from '../common/json'
import { array, capability, fields, hash, id, integer, object, Payload, unique } from '../common/validation'
import { Agent } from '../models/assets'
import { Order, OrderItem } from '../models/order'
import { FinancePort } from '../ports/finance'

export function checkDependencies(items: OrderItem[]): void {
  const graph = new Map(items.map(i => [i.subtask_id, i.dependencies]))
  check(graph.size === items.length, 'INVALID_ARGUMENT', '子任务编号重复')
  const visiting = new Set<string>(), visited = new Set<string>()
  function visit(node: string): void {
    check(graph.has(node), 'INVALID_ARGUMENT', '依赖子任务不存在')
    check(!visiting.has(node), 'INVALID_ARGUMENT', '子任务依赖存在环')
    if (visited.has(node)) return
    visiting.add(node)
    for (const dependency of graph.get(node)!) visit(dependency)
    visiting.delete(node)
    visited.add(node)
  }
  for (const node of graph.keys()) visit(node)
}

export async function createOrder(s: LedgerSession, p: Payload, funds: FinancePort): Promise<Order> {
  fields(p, ['order_id', 'task_id', 'task_revision', 'plan_id', 'requirements_hash', 'plan_hash',
    'input_hashes', 'items', 'total_amount'])
  const order_id = id(p.order_id, 'order_id'), task_id = id(p.task_id, 'task_id')
  check(!await s.get(`ORDER/${order_id}`), 'CONFLICT', '订单已经存在')
  check(!await s.get(`TASK/${task_id}`), 'CONFLICT', '该任务已有有效订单')
  const items: OrderItem[] = array(p.items, 'items', 1, 100).map(value => {
    const part = object(value)
    fields(part, ['subtask_id', 'agent_id', 'org_id', 'capability', 'price', 'dependencies'])
    return {
      subtask_id: id(part.subtask_id), agent_id: id(part.agent_id), org_id: id(part.org_id),
      capability: capability(part.capability), price: integer(part.price, 'price'),
      dependencies: unique(array(part.dependencies, 'dependencies', 0, 100).map(v => id(v)), 'dependencies'),
    }
  })
  checkDependencies(items)
  let total = 0
  for (const item of items) {
    const agent = await s.must<Agent>(`AGENT/${item.agent_id}`)
    check(agent.org_id === item.org_id && agent.capabilities.includes(item.capability)
      && agent.status === 'AVAILABLE', 'INVALID_STATE', '服务归属、能力或登记状态不符')
    check(agent.price === item.price, 'PRICE_CHANGED', '报价已变化，需要重新确认')
    total = integer(total + item.price, 'total_amount')
  }
  const total_amount = integer(p.total_amount, 'total_amount')
  check(total === total_amount, 'INVALID_ARGUMENT', '明细合计与订单总价不符')
  const snapshot = {
    task_id, task_revision: integer(p.task_revision, 'task_revision', 1), plan_id: id(p.plan_id, 'plan_id'),
    requirements_hash: hash(p.requirements_hash),
    input_hashes: array(p.input_hashes, 'input_hashes', 1, 100).map(hash), items, total_amount,
  }
  check(digest(snapshot) === hash(p.plan_hash), 'HASH_MISMATCH', '方案摘要不符')
  const order: Order = {
    ...snapshot, order_id, user_id: s.actor.actor_id, plan_hash: p.plan_hash as string,
    escrow_amount: 0, escrow_tx_id: '', status: 'ESCROWED', current_round: 1, redo_subtask_ids: [],
  }
  await funds.escrow(s, order)
  check(order.total_amount === total_amount && order.escrow_amount === total_amount
    && order.escrow_tx_id === s.tx_id && order.status === 'ESCROWED',
  'INTEGRATION_ERROR', '07 托管接口没有满足订单后置条件')
  s.put(`ORDER/${order_id}`, order)
  s.put(`TASK/${task_id}`, { task_id, order_id })
  s.action('ORDER_CREATED', { order_id, plan_hash: order.plan_hash }, order_id)
  s.action('ORDER_ESCROWED', { total_amount, escrow_tx_id: s.tx_id }, order_id)
  return order
}
