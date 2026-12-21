import { Context } from 'fabric-contract-api'
import { check } from '../common/errors'
import { caller, readOrder } from '../common/identity'
import { LedgerSession } from '../common/ledger'
import { canonical, parseObject } from '../common/json'
import { fields, hash, id, integer, text } from '../common/validation'
import { Evidence, Failure, History, Receipt } from '../models/assets'
import { Order } from '../models/order'
import { Settlement } from '../models/settlement'
import { Wallet } from '../models/wallet'
import { receiptKey } from './transactions'
import { queryReview } from './review'

export type QueryOperation = 'GetAgent' | 'GetOrder' | 'GetOrderByTask' | 'GetEvidence'
  | 'VerifyEvidence' | 'GetFailure' | 'GetRequestReceipt' | 'GetOrderHistory' | 'GetReview'
  | 'GetSettlement' | 'GetWallet'
export async function queryTransaction(ctx: Context, operation: QueryOperation, json: string): Promise<string> {
  const s = new LedgerSession(ctx, caller(ctx)), p = parseObject(json)
  if (operation === 'GetReview') return canonical(await queryReview(s, p))
  if (operation === 'GetWallet') {
    fields(p, ['wallet_id'])
    const wallet_id = id(p.wallet_id, 'wallet_id')
    const permitted = s.actor.role === 'CLIENT'
      ? s.actor.actor_id === wallet_id
      : (s.actor.role === 'PROVIDER' || s.actor.role === 'ORG_SERVICE')
        && s.actor.org_id === wallet_id
    check(permitted, 'FORBIDDEN', '无权查询该钱包')
    const wallet = await s.must<Wallet>(`WALLET/${wallet_id}`)
    check(wallet.wallet_id === wallet_id && wallet.owner_id === wallet_id
      && wallet.owner_msp === s.actor.msp,
      'INTEGRATION_ERROR', '钱包索引与资产不符')
    return canonical(wallet)
  }
  if (operation === 'GetAgent') {
    fields(p, ['agent_id'])
    return canonical(await s.must(`AGENT/${id(p.agent_id)}`))
  }
  if (operation === 'GetRequestReceipt') {
    fields(p, ['operation', 'idempotency_key'])
    const key = receiptKey(s, text(p.operation, 'operation', 64), text(p.idempotency_key, 'idempotency_key', 128))
    return canonical(await s.must<Receipt>(key))
  }
  let order_id: string
  if (operation === 'GetOrderByTask') {
    fields(p, ['task_id'])
    order_id = (await s.must<{ order_id: string }>(`TASK/${id(p.task_id)}`)).order_id
  } else order_id = id(p.order_id, 'order_id')
  const order = await s.must<Order>(`ORDER/${order_id}`)
  readOrder(s.actor, order)
  switch (operation) {
    case 'GetSettlement': {
      fields(p, ['order_id'])
      const settlement = await s.must<Settlement>(`SETTLEMENT/${order_id}`)
      check(settlement.order_id === order_id && settlement.review_id
        && settlement.settlement_tx_id === order.settlement_tx_id && order.status === 'SETTLED',
      'INTEGRATION_ERROR', '结算记录与订单不符')
      return canonical(settlement)
    }
    case 'GetOrder':
      fields(p, ['order_id'])
      return canonical(order)
    case 'GetOrderByTask': return canonical(order)
    case 'GetEvidence':
    case 'VerifyEvidence': {
      fields(p, ['order_id', 'artifact_id', 'version', ...(operation === 'VerifyEvidence' ? ['sha256'] : [])])
      const artifact_id = id(p.artifact_id), version = integer(p.version, 'version', 1)
      const evidence = await s.must<Evidence>(`EVIDENCE/${order_id}/${artifact_id}/${version}`)
      if (operation === 'GetEvidence') return canonical(evidence)
      const submitted_sha256 = hash(p.sha256)
      return canonical({ order_id, artifact_id, version, stored_sha256: evidence.sha256,
        submitted_sha256, matched: evidence.sha256 === submitted_sha256, tx_id: evidence.tx_id })
    }
    case 'GetFailure':
      fields(p, ['order_id', 'round', 'subtask_id', 'attempt'])
      return canonical(await s.must<Failure>(`FAILURE/${order_id}/${integer(p.round, 'round', 1, 2)}/${id(p.subtask_id)}/${integer(p.attempt, 'attempt', 1, 2)}`))
    case 'GetOrderHistory': {
      fields(p, ['order_id'], ['cursor', 'limit'])
      const limit = p.limit === undefined ? 50 : integer(p.limit, 'limit', 1, 100)
      const cursor = p.cursor === undefined ? '' : id(p.cursor, 'cursor')
      const prefix = `HISTORY/${order_id}/`, start = prefix + cursor
      const iterator = await ctx.stub.getStateByRange(start, prefix + '\uffff')
      const items: History[] = []
      try {
        while (true) {
          const next = await iterator.next()
          if (next.value && next.value.key > start) {
            items.push(JSON.parse(Buffer.from(next.value.value).toString('utf8')) as History)
          }
          if (next.done || items.length > limit) break
        }
      } finally { await iterator.close() }
      return canonical({ items: items.slice(0, limit), next_cursor: items.length > limit ? items[limit - 1].tx_id : null })
    }
  }
}
