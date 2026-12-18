import { Context } from 'fabric-contract-api'
import { check } from '../common/errors'
import { caller, requireRole, Role } from '../common/identity'
import { LedgerSession } from '../common/ledger'
import { canonical, digest, parseObject } from '../common/json'
import { id, integer, Payload, text } from '../common/validation'
import { Receipt } from '../models/assets'
import { FinancePort } from '../ports/finance'
import { registerAgent, updateAgentPrice } from './registry'
import { createOrder } from './orders'
import { submitEvidence } from './evidence'
import { recordFailure } from './failures'

export type WriteOperation = 'RegisterAgent' | 'UpdateAgentPrice' | 'CreateOrderAndEscrow' | 'SubmitEvidence' | 'RecordFailure'
const ROLES: Record<WriteOperation, Role> = {
  RegisterAgent: 'PROVIDER', UpdateAgentPrice: 'PROVIDER', CreateOrderAndEscrow: 'CLIENT',
  SubmitEvidence: 'ORG_SERVICE', RecordFailure: 'ORG_SERVICE',
}
export function receiptKey(s: LedgerSession, operation: string, key: string): string {
  text(key, 'idempotency_key', 128)
  check(/^[A-Za-z][A-Za-z0-9]{0,63}$/.test(operation), 'INVALID_ARGUMENT', '操作名格式错误')
  return `REQUEST/${s.actor.msp}/${s.actor.actor_id}/${operation}/${digest(key)}`
}
function businessIdentity(operation: WriteOperation, p: Payload): string[] | undefined {
  if (operation === 'UpdateAgentPrice') return undefined
  if (operation === 'RegisterAgent') return [id(p.agent_id)]
  if (operation === 'CreateOrderAndEscrow') return [id(p.order_id)]
  if (operation === 'SubmitEvidence') return [id(p.order_id), id(p.artifact_id), String(integer(p.version, 'version', 1))]
  return [id(p.order_id), String(integer(p.round, 'round', 1, 2)), id(p.subtask_id), String(integer(p.attempt, 'attempt', 1, 2))]
}
function matches(s: LedgerSession, receipt: Receipt, operation: string, request_hash: string): void {
  check(receipt.actor_id === s.actor.actor_id && receipt.owner_msp === s.actor.msp
    && receipt.operation === operation && receipt.request_hash === request_hash,
  'CONFLICT', '业务标识或幂等键已用于不同请求')
}
export async function writeTransaction(ctx: Context, operation: WriteOperation, json: string, key: string, funds: FinancePort): Promise<string> {
  const actor = caller(ctx)
  requireRole(actor, ROLES[operation])
  const s = new LedgerSession(ctx, actor), p = parseObject(json), request_hash = digest(p)
  const requestKey = receiptKey(s, operation, key)
  const previous = await s.get<Receipt>(requestKey)
  if (previous) {
    matches(s, previous, operation, request_hash)
    return canonical(previous)
  }
  const identity = businessIdentity(operation, p)
  const businessKey = identity ? `COMMAND/${operation}/${digest(identity)}` : undefined
  if (businessKey) {
    const original = await s.get<Receipt>(businessKey)
    if (original) {
      matches(s, original, operation, request_hash)
      s.put(requestKey, original)
      await s.flush()
      return canonical(original)
    }
  }
  let result: unknown
  switch (operation) {
    case 'RegisterAgent': result = await registerAgent(s, p); break
    case 'UpdateAgentPrice': result = await updateAgentPrice(s, p); break
    case 'CreateOrderAndEscrow': result = await createOrder(s, p, funds); break
    case 'SubmitEvidence': result = await submitEvidence(s, p); break
    case 'RecordFailure': result = await recordFailure(s, p, funds); break
  }
  const receipt: Receipt = {
    actor_id: actor.actor_id, owner_msp: actor.msp, operation, request_hash,
    business_id: id(operation === 'RegisterAgent' || operation === 'UpdateAgentPrice' ? p.agent_id : p.order_id),
    tx_id: s.tx_id, created_at: s.created_at, result,
  }
  s.put(requestKey, receipt)
  if (businessKey) s.put(businessKey, receipt)
  await s.flush()
  return canonical(receipt)
}
