import { Context } from 'fabric-contract-api'
import { Order } from '../models/order'
import { check } from './errors'
import { id } from './validation'

export type Role = 'CLIENT' | 'PROVIDER' | 'ORG_SERVICE' | 'PLATFORM_SERVICE'
  | 'AI_REVIEWER' | 'SUPERVISOR' | 'INITIALIZER'
export interface Caller { actor_id: string; msp: string; org_id: string; role: Role }
export const ORGANIZATIONS: Readonly<Record<string, string>> = Object.freeze({
  Org1MSP: 'ORG-001', Org2MSP: 'ORG-002', Org3MSP: 'ORG-003', Org4MSP: 'ORG-004',
})
const ROLES: Readonly<Record<string, readonly Role[]>> = Object.freeze({
  Org1MSP: ['CLIENT', 'PLATFORM_SERVICE'], Org2MSP: ['PROVIDER', 'ORG_SERVICE'],
  Org3MSP: ['PROVIDER', 'ORG_SERVICE'], Org4MSP: ['AI_REVIEWER', 'SUPERVISOR', 'INITIALIZER'],
})
export function caller(ctx: Context): Caller {
  const msp = ctx.clientIdentity.getMSPID()
  const role = ctx.clientIdentity.getAttributeValue('trustagent.role') as Role | null
  const actor = ctx.clientIdentity.getAttributeValue('trustagent.actor_id')
  check(Object.hasOwn(ROLES, msp) && role && ROLES[msp].includes(role) && actor,
    'FORBIDDEN', '缺少可信身份属性或组织角色不符')
  return { actor_id: id(actor, 'actor_id'), msp, org_id: ORGANIZATIONS[msp], role }
}
export function requireRole(actor: Caller, role: Role): void {
  check(actor.role === role, 'FORBIDDEN', '当前签名角色无权执行该操作')
}
export function readOrder(actor: Caller, order: Order): void {
  const permitted = actor.role === 'CLIENT' ? actor.actor_id === order.user_id
    : actor.role === 'PLATFORM_SERVICE' || actor.role === 'AI_REVIEWER' || actor.role === 'SUPERVISOR'
      || ((actor.role === 'PROVIDER' || actor.role === 'ORG_SERVICE') && order.items.some(i => i.org_id === actor.org_id))
  check(permitted, 'FORBIDDEN', '无权读取该订单')
}
