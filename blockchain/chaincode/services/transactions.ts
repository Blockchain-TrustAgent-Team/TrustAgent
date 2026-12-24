import { Context } from 'fabric-contract-api'
import { check } from '../common/errors'
import { caller, Caller, Role } from '../common/identity'
import { LedgerSession } from '../common/ledger'
import { canonical, digest, parseObject } from '../common/json'
import { id, integer, Payload, text } from '../common/validation'
import { Receipt } from '../models/assets'
import { FinancePort } from '../ports/finance'
import { ReviewPort, unavailableReview } from '../ports/review'
import { castVote, openReview } from './review'
import { registerAgent, updateAgentPrice, retireAgent } from './registry'
import { createOrder } from './orders'
import { submitEvidence } from './evidence'
import { recordFailure } from './failures'
import { initializeFinanceTransaction } from './initialize-finance'

interface Operation {
  roles: readonly Role[]
  businessId?: 'agent_id' | 'order_id' | 'review_id'
  businessIdLiteral?: string
  identity: (p: Payload, actor: Caller) => string[] | undefined
  run: (s: LedgerSession, p: Payload, funds: FinancePort, reviews: ReviewPort) => Promise<unknown>
}
const operations = {
  InitializeFinance: {
    roles: ['INITIALIZER'], businessIdLiteral: 'FINANCE_INITIALIZED',
    identity: (_p, actor) => [actor.msp, actor.actor_id], run: initializeFinanceTransaction,
  },
  RegisterAgent: {
    roles: ['PROVIDER'], businessId: 'agent_id', identity: p => [id(p.agent_id)], run: registerAgent,
  },
  UpdateAgentPrice: {
    roles: ['PROVIDER'], businessId: 'agent_id', identity: () => undefined, run: updateAgentPrice,
  },
  RetireAgent: {
    roles: ['PROVIDER'], businessId: 'agent_id', identity: p => [id(p.agent_id)], run: retireAgent,
  },
  CreateOrderAndEscrow: {
    roles: ['CLIENT'], businessId: 'order_id', identity: p => [id(p.order_id)], run: createOrder,
  },
  SubmitEvidence: {
    roles: ['ORG_SERVICE'], businessId: 'order_id',
    identity: p => [id(p.order_id), id(p.artifact_id), String(integer(p.version, 'version', 1))], run: submitEvidence,
  },
  RecordFailure: {
    roles: ['ORG_SERVICE'], businessId: 'order_id',
    identity: p => [id(p.order_id), String(integer(p.round, 'round', 1, 2)), id(p.subtask_id), String(integer(p.attempt, 'attempt', 1, 2))],
    run: recordFailure,
  },
  StartReview: {
    roles: ['PLATFORM_SERVICE'], businessId: 'review_id',
    identity: p => [id(p.order_id), String(integer(p.round, 'round', 1, 2))],
    run: (s, p, _funds, reviews) => openReview(s, p, reviews),
  },
  SubmitVote: {
    roles: ['CLIENT', 'AI_REVIEWER', 'SUPERVISOR'], businessId: 'review_id',
    identity: (p, actor) => [id(p.review_id), String(integer(p.round, 'round', 1, 2)), actor.msp, actor.actor_id],
    run: (s, p, _funds, reviews) => castVote(s, p, reviews),
  },
} satisfies Record<string, Operation>
export type WriteOperation = keyof typeof operations
export function receiptKey(s: LedgerSession, operation: string, key: string): string {
  text(key, 'idempotency_key', 128)
  check(/^[A-Za-z][A-Za-z0-9]{0,63}$/.test(operation), 'INVALID_ARGUMENT', '操作名格式错误')
  return `REQUEST/${s.actor.msp}/${s.actor.actor_id}/${operation}/${digest(key)}`
}
function matches(s: LedgerSession, receipt: Receipt, operation: string, request_hash: string): void {
  check(receipt.actor_id === s.actor.actor_id && receipt.owner_msp === s.actor.msp
    && receipt.operation === operation && receipt.request_hash === request_hash,
  'CONFLICT', '业务标识或幂等键已用于不同请求')
}
export async function writeTransaction(ctx: Context, operation: WriteOperation, json: string, key: string,
  funds: FinancePort, reviews: ReviewPort = unavailableReview): Promise<string> {
  const actor = caller(ctx)
  const spec: Operation = operations[operation]
  check(spec.roles.includes(actor.role), 'FORBIDDEN', '当前签名角色无权执行该操作')
  const s = new LedgerSession(ctx, actor), p = parseObject(json), request_hash = digest(p)
  const requestKey = receiptKey(s, operation, key)
  const previous = await s.get<Receipt>(requestKey)
  if (previous) {
    matches(s, previous, operation, request_hash)
    return canonical(previous)
  }
  const identity = spec.identity(p, actor)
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
  const result = await spec.run(s, p, funds, reviews)
  const receipt: Receipt = {
    actor_id: actor.actor_id, owner_msp: actor.msp, operation, request_hash,
    business_id: spec.businessIdLiteral ?? id(p[spec.businessId!]),
    tx_id: s.tx_id, created_at: s.created_at, result,
  }
  s.put(requestKey, receipt)
  if (businessKey) s.put(businessKey, receipt)
  await s.flush()
  return canonical(receipt)
}
