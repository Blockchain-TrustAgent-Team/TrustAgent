import { Context } from 'fabric-contract-api'
import { Action, History } from '../models/assets'
import { Caller } from './identity'
import { canonical } from './json'
import { check } from './errors'

export class LedgerSession {
  private readonly cache = new Map<string, unknown>()
  private readonly writes = new Map<string, unknown>()
  private readonly actions: Action[] = []
  readonly tx_id: string
  readonly created_at: string
  constructor(readonly ctx: Context, readonly actor: Caller) {
    this.tx_id = ctx.stub.getTxID()
    const timestamp = ctx.stub.getTxTimestamp()
    const millis = Number(timestamp.seconds.toString()) * 1000 + Math.floor(timestamp.nanos / 1000000)
    check(Number.isSafeInteger(millis) && Math.abs(millis) <= 8640000000000000,
      'INVALID_ARGUMENT', '交易时间无效')
    this.created_at = new Date(millis).toISOString()
  }
  async get<T>(key: string): Promise<T | undefined> {
    if (!this.cache.has(key)) {
      const bytes = await this.ctx.stub.getState(key)
      this.cache.set(key, bytes.length ? JSON.parse(Buffer.from(bytes).toString('utf8')) : undefined)
    }
    return this.cache.get(key) as T | undefined
  }
  async must<T>(key: string): Promise<T> {
    const value = await this.get<T>(key)
    check(value !== undefined, 'NOT_FOUND', '链上记录不存在')
    return value
  }
  put(key: string, value: unknown): void {
    this.cache.set(key, value)
    this.writes.set(key, value)
  }
  action(type: string, data: unknown, order_id?: string): void {
    this.actions.push(order_id ? { type, data, order_id } : { type, data })
  }
  async flush(): Promise<void> {
    for (const order_id of new Set(this.actions.flatMap(a => a.order_id ? [a.order_id] : []))) {
      const record: History = { order_id, tx_id: this.tx_id, created_at: this.created_at,
        actions: this.actions.filter(a => a.order_id === order_id) }
      this.put(`HISTORY/${order_id}/${this.tx_id}`, record)
    }
    // 在第一次 putState 前序列化全部待写值，防止集成模块带入 undefined 等不确定数据。
    const entries = [...this.writes].sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)
      .map(([key, value]) => [key, Buffer.from(canonical(value))] as const)
    const event = this.actions.length ? Buffer.from(canonical({ tx_id: this.tx_id, actions: this.actions })) : undefined
    for (const [key, value] of entries) await this.ctx.stub.putState(key, value)
    if (event) this.ctx.stub.setEvent('TrustAgentActions', event)
  }
}
