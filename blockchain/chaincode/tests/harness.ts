import assert from 'node:assert/strict'
import { Context } from 'fabric-contract-api'
import { createHash } from 'node:crypto'
import { TrustAgentContract } from '../contracts/trustagent'
import { Caller, caller } from '../common/identity'
import { LedgerSession } from '../common/ledger'
import { canonical, digest } from '../common/json'
import { ChaincodeError } from '../common/errors'
import { REQUIRED_KINDS } from '../common/validation'
import { Evidence, ManifestItem, Receipt } from '../models/assets'
import { Order, OrderItem } from '../models/order'
import { FinancePort } from '../ports/finance'
import { QueryOperation } from '../services/queries'
import { WriteOperation } from '../services/transactions'

export const actors = {
  buyer: { actor_id: 'USR-001', msp: 'Org1MSP', role: 'CLIENT', org_id: 'ORG-001' },
  otherBuyer: { actor_id: 'USR-002', msp: 'Org1MSP', role: 'CLIENT', org_id: 'ORG-001' },
  provider2: { actor_id: 'PROVIDER-002', msp: 'Org2MSP', role: 'PROVIDER', org_id: 'ORG-002' },
  provider3: { actor_id: 'PROVIDER-003', msp: 'Org3MSP', role: 'PROVIDER', org_id: 'ORG-003' },
  service2: { actor_id: 'SERVICE-002', msp: 'Org2MSP', role: 'ORG_SERVICE', org_id: 'ORG-002' },
  service3: { actor_id: 'SERVICE-003', msp: 'Org3MSP', role: 'ORG_SERVICE', org_id: 'ORG-003' },
  platform: { actor_id: 'PLATFORM-001', msp: 'Org1MSP', role: 'PLATFORM_SERVICE', org_id: 'ORG-001' },
  reviewer: { actor_id: 'REVIEWER-001', msp: 'Org4MSP', role: 'AI_REVIEWER', org_id: 'ORG-004' },
} satisfies Record<string, Caller>

// 仅测试：真实 Fabric 的 getState 看不到待提交写集；版本冲突在 commit 时检查。
export class Harness {
  readonly state = new Map<string, Buffer>()
  private readonly versions = new Map<string, number>()
  private sequence = 0
  seed(key: string, value: unknown): void {
    this.state.set(key, Buffer.from(canonical(value)))
    this.versions.set(key, (this.versions.get(key) ?? 0) + 1)
  }
  get<T>(key: string): T { return JSON.parse(this.state.get(key)!.toString('utf8')) as T }
  snapshot(): string { return JSON.stringify([...this.state].map(([k, v]) => [k, v.toString()])) }
  begin(actor: Caller) {
    const snapshot = new Map(this.state), versions = new Map(this.versions)
    const reads = new Map<string, number>(), writes = new Map<string, Buffer>(), events: unknown[] = []
    const tx_id = `test-tx-${String(++this.sequence).padStart(6, '0')}`
    const ctx = {
      clientIdentity: {
        getMSPID: () => actor.msp,
        getAttributeValue: (name: string) => name === 'trustagent.role' ? actor.role : actor.actor_id,
      },
      stub: {
        getTxID: () => tx_id,
        getTxTimestamp: () => ({ seconds: { toString: () => '1797552000' }, nanos: 123000000 }),
        getState: async (key: string) => {
          reads.set(key, versions.get(key) ?? 0)
          return snapshot.get(key) ?? Buffer.alloc(0)
        },
        putState: async (key: string, bytes: Uint8Array) => { writes.set(key, Buffer.from(bytes)) },
        setEvent: (name: string, bytes: Buffer) => { events.push({ name, payload: JSON.parse(bytes.toString()) }) },
        getStateByRange: async (start: string, end: string) => {
          const rows = [...snapshot].filter(([key]) => key >= start && key < end).sort(([a], [b]) => a < b ? -1 : 1)
          let index = 0
          return {
            next: async () => index < rows.length
              ? { done: false, value: { key: rows[index][0], value: rows[index++][1] } }
              : { done: true },
            close: async () => {},
          }
        },
      },
    } as unknown as Context
    return {
      ctx, tx_id, writes, events,
      commit: () => {
        for (const [key, version] of reads) assert.equal(this.versions.get(key) ?? 0, version, 'MVCC_READ_CONFLICT')
        for (const [key, bytes] of writes) {
          this.state.set(key, bytes)
          this.versions.set(key, (this.versions.get(key) ?? 0) + 1)
        }
      },
    }
  }
  async write(contract: TrustAgentContract, actor: Caller, op: WriteOperation, payload: unknown, key?: string): Promise<Receipt> {
    const tx = this.begin(actor)
    const result = await contract[op](tx.ctx, JSON.stringify(payload), key ?? tx.tx_id)
    tx.commit()
    return JSON.parse(result) as Receipt
  }
  async query<T>(contract: TrustAgentContract, actor: Caller, op: QueryOperation, payload: unknown): Promise<T> {
    const tx = this.begin(actor)
    const result = await contract[op](tx.ctx, JSON.stringify(payload))
    assert.equal(tx.writes.size, 0, '查询不能产生写集')
    assert.equal(tx.events.length, 0)
    return JSON.parse(result) as T
  }
}

// 仅记录调用次数和填写接口后置条件，不是钱包或结算实现。不会进入生产 dist。
export const recordingFinance: FinancePort = {
  async escrow(s, order) {
    const key = `TEST_FINANCE/${order.order_id}`
    const record = await s.get<{ escrows: number; refunds: number }>(key) ?? { escrows: 0, refunds: 0 }
    s.put(key, { ...record, escrows: record.escrows + 1 })
    order.escrow_amount = order.total_amount
    order.escrow_tx_id = s.tx_id
  },
  async refund(s, order, reason) {
    const key = `TEST_FINANCE/${order.order_id}`
    const record = await s.must<{ escrows: number; refunds: number }>(key)
    s.put(key, { ...record, refunds: record.refunds + 1 })
    order.status = 'REFUNDED'
    order.escrow_amount = 0
    order.refund_reason = reason
    order.refund_tx_id = s.tx_id
  },
}
export const sha = (value: string) => createHash('sha256').update(value).digest('hex')
export const items: OrderItem[] = [
  { subtask_id: 'SUB-001', agent_id: 'AGT-001', org_id: 'ORG-002', capability: 'data_cleaning', price: 100, dependencies: [] },
  { subtask_id: 'SUB-002', agent_id: 'AGT-002', org_id: 'ORG-002', capability: 'data_analysis', price: 200, dependencies: ['SUB-001'] },
  { subtask_id: 'SUB-003', agent_id: 'AGT-003', org_id: 'ORG-003', capability: 'visualization', price: 150, dependencies: ['SUB-002'] },
  { subtask_id: 'SUB-004', agent_id: 'AGT-004', org_id: 'ORG-003', capability: 'insight', price: 200, dependencies: ['SUB-002'] },
  { subtask_id: 'SUB-005', agent_id: 'AGT-005', org_id: 'ORG-003', capability: 'report', price: 250, dependencies: ['SUB-002', 'SUB-003', 'SUB-004'] },
]
export function orderPayload(parts = items, overrides: Record<string, unknown> = {}) {
  const snapshot = { task_id: 'TSK-001', task_revision: 1, plan_id: 'PLN-001', requirements_hash: sha('需求'),
    input_hashes: [sha('input.csv')], items: structuredClone(parts), total_amount: parts.reduce((n, i) => n + i.price, 0) }
  return { ...snapshot, plan_hash: digest(snapshot), order_id: 'ORD-001', ...overrides }
}
export async function fixture(funds: FinancePort = recordingFinance, create = true) {
  const h = new Harness(), contract = new TrustAgentContract(funds)
  for (const item of items) {
    await h.write(contract, item.org_id === 'ORG-002' ? actors.provider2 : actors.provider3, 'RegisterAgent', {
      agent_id: item.agent_id, name: item.capability, org_id: item.org_id,
      capabilities: [item.capability], price: item.price, description: '中文服务', service_key: `demo-${item.capability}`,
    })
  }
  if (create) await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload(), 'confirm')
  return { h, contract }
}
export function evidencePayload(item = items[0], kind = REQUIRED_KINDS[item.capability][0], version = 1, round = 1) {
  return { order_id: 'ORD-001', round, subtask_id: item.subtask_id, agent_id: item.agent_id,
    artifact_id: `ART-${kind}`, version, sha256: sha(`${kind}-${version}`), kind }
}
export function failurePayload(attempt = 1, overrides: Record<string, unknown> = {}) {
  return { order_id: 'ORD-001', round: 1, subtask_id: 'SUB-001', attempt,
    execution_id: `EXE-${attempt}`, error_code: 'EXECUTION_ERROR', ...overrides }
}
export async function complete(h: Harness, contract: TrustAgentContract): Promise<ManifestItem[]> {
  const manifest: ManifestItem[] = []
  for (const item of items) for (const kind of REQUIRED_KINDS[item.capability]) {
    const receipt = await h.write(contract, item.org_id === 'ORG-002' ? actors.service2 : actors.service3,
      'SubmitEvidence', evidencePayload(item, kind))
    const { artifact_id, version, sha256 } = receipt.result as Evidence
    manifest.push({ artifact_id, version, sha256 })
  }
  return manifest.sort((a, b) => a.artifact_id < b.artifact_id ? -1 : 1)
}
export function session(h: Harness, actor: Caller = actors.platform): LedgerSession {
  const { ctx } = h.begin(actor)
  return new LedgerSession(ctx, caller(ctx))
}
export function rejects(code: string) {
  return (error: unknown) => error instanceof ChaincodeError && error.code === code
}
export function startRoundTwoFixture(h: Harness, manifest: ManifestItem[], redo = ['SUB-003', 'SUB-005']): Order {
  // 模拟已经由 07 执行完首轮拒绝的账本快照；不伪装成真实投票或交易。
  h.seed('REVIEW/ORD-001/1', { order_id: 'ORD-001', review_id: 'REV-001', round: 1,
    status: 'REJECTED', manifest, artifact_manifest_hash: digest(manifest) })
  const order = { ...h.get<Order>('ORDER/ORD-001'), status: 'REVISING' as const, current_round: 2 as const, redo_subtask_ids: redo }
  h.seed('ORDER/ORD-001', order)
  return order
}
