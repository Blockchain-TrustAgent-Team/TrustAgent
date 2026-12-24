import { LedgerSession } from '../common/ledger'
import { check } from '../common/errors'
import { array, capability, fields, id, integer, Payload, text, unique } from '../common/validation'
import { Agent } from '../models/assets'
import { Order } from '../models/order'

export async function registerAgent(s: LedgerSession, p: Payload): Promise<Agent> {
  fields(p, ['agent_id', 'name', 'capabilities', 'price'], ['org_id', 'description', 'service_key'])
  const agent_id = id(p.agent_id, 'agent_id')
  check(p.org_id === undefined || p.org_id === s.actor.org_id, 'FORBIDDEN', '组织与签名不符')
  if (p.description !== undefined) text(p.description, 'description', 10000, true)
  if (p.service_key !== undefined) text(p.service_key, 'service_key', 100)
  const agent: Agent = {
    agent_id, name: text(p.name, 'name', 200), org_id: s.actor.org_id, owner_msp: s.actor.msp,
    capabilities: unique(array(p.capabilities, 'capabilities', 1, 5).map(capability), 'capabilities'),
    price: integer(p.price, 'price'), status: 'AVAILABLE',
  }
  check(!await s.get(`AGENT/${agent_id}`), 'CONFLICT', '智能体已存在')
  s.put(`AGENT/${agent_id}`, agent)
  s.action('AGENT_REGISTERED', { agent_id })
  return agent
}

export async function updateAgentPrice(s: LedgerSession, p: Payload): Promise<Agent> {
  fields(p, ['agent_id', 'price'], ['org_id'])
  const agent_id = id(p.agent_id, 'agent_id')
  const price = integer(p.price, 'price')
  const agent = await s.must<Agent>(`AGENT/${agent_id}`)
  check(agent.status !== 'RETIRED', 'INVALID_STATE', '智能体已下架')
  check(agent.owner_msp === s.actor.msp && agent.org_id === s.actor.org_id
    && (p.org_id === undefined || p.org_id === s.actor.org_id), 'FORBIDDEN', '不能修改其他组织的报价')
  const updated = { ...agent, price }
  s.put(`AGENT/${agent_id}`, updated)
  s.action('AGENT_PRICE_UPDATED', { agent_id, price })
  return updated
}

export async function retireAgent(s: LedgerSession, p: Payload): Promise<Agent> {
  fields(p, ['agent_id'], ['org_id'])
  const agent_id = id(p.agent_id, 'agent_id')
  const agent = await s.must<Agent>(`AGENT/${agent_id}`)
  check(agent.owner_msp === s.actor.msp && agent.org_id === s.actor.org_id
    && (p.org_id === undefined || p.org_id === s.actor.org_id), 'FORBIDDEN', '不能下架其他组织的智能体')
  if (agent.status === 'RETIRED') return agent
  // 范围读取同时覆盖升级前的订单；Fabric 会校验读取集及范围幻读。
  const iterator = await s.ctx.stub.getStateByRange('ORDER/', 'ORDER/\uffff')
  try {
    while (true) {
      const row = await iterator.next()
      if (row.value) {
        const order = JSON.parse(Buffer.from(row.value.value).toString('utf8')) as Order
        check(['SETTLED', 'REFUNDED'].includes(order.status)
          || !order.items.some(item => item.agent_id === agent_id),
        'INVALID_STATE', '智能体有关联的未结束订单，不能下架')
      }
      if (row.done) break
    }
  } finally { await iterator.close() }
  const updated: Agent = { ...agent, status: 'RETIRED', retirement_tx_id: s.tx_id, retired_at: s.created_at }
  s.put(`AGENT/${agent_id}`, updated)
  s.action('AGENT_RETIRED', { agent_id })
  return updated
}
