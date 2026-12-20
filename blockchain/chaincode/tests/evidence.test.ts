import assert from 'node:assert/strict'
import { test } from 'node:test'
import { digest } from '../common/json'
import { Order } from '../models/order'
import { Evidence, ManifestItem } from '../models/assets'
import { computeRedoSubtasks, validateManifest } from '../services/manifest'
import { actors, complete, evidencePayload, fixture, items, orderPayload, rejects, session, sha, startRoundTwoFixture } from './harness'

test('六种必交成果存证，原始字节摘要匹配、修改副本不匹配', async () => {
  const { h, contract } = await fixture()
  const manifest = await complete(h, contract)
  assert.equal(manifest.length, 6)
  const entry = manifest[0]
  const query = { order_id: 'ORD-001', artifact_id: entry.artifact_id, version: entry.version }
  const original = await h.query<{ matched: boolean }>(contract, actors.buyer, 'VerifyEvidence', { ...query, sha256: entry.sha256 })
  const modified = await h.query<{ matched: boolean }>(contract, actors.buyer, 'VerifyEvidence', { ...query, sha256: sha('modified byte') })
  assert.equal(original.matched, true)
  assert.equal(modified.matched, false)
  await assert.rejects(h.query(contract, actors.buyer, 'GetEvidence', { ...query, version: 99 }), rejects('NOT_FOUND'))
  const before = h.snapshot()
  const validated = await validateManifest(session(h), h.get('ORDER/ORD-001'), manifest, digest(manifest))
  assert.equal(validated.evidence.length, 6)
  assert.equal(h.snapshot(), before, '清单校验不得自行开始验收')
})

test('成果同版本重放返回原交易，内容冲突和跳跃版本被拒绝', async () => {
  const { h, contract } = await fixture()
  const payload = evidencePayload()
  const original = await h.write(contract, actors.service2, 'SubmitEvidence', payload, 'evidence')
  for (const key of ['evidence', 'alias']) assert.deepEqual(await h.write(contract, actors.service2, 'SubmitEvidence', payload, key), original)
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...payload, sha256: sha('changed') }), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...payload, version: 3 }), rejects('CONFLICT'))
  const next = { ...payload, version: 2, sha256: sha('v2') }
  await h.write(contract, actors.service2, 'SubmitEvidence', next)
  const previous = await h.query<Evidence>(contract, actors.buyer, 'GetEvidence',
    { order_id: payload.order_id, artifact_id: payload.artifact_id, version: 1 })
  assert.equal(previous.sha256, payload.sha256)
  assert.equal(previous.tx_id, original.tx_id)
  // 旧版本合法原请求重放仍返回原存证；不能覆盖已经存在的版本。
  assert.deepEqual(await h.write(contract, actors.service2, 'SubmitEvidence', payload, 'late-alias'), original)
})

test('存证验证执行组织、智能体、类型、摘要和轮次', async () => {
  const { h, contract } = await fixture()
  const payload = evidencePayload()
  await assert.rejects(h.write(contract, actors.service3, 'SubmitEvidence', payload), rejects('FORBIDDEN'))
  await assert.rejects(h.write(contract, actors.provider2, 'SubmitEvidence', payload), rejects('FORBIDDEN'))
  for (const patch of [{ agent_id: 'AGT-002' }, { kind: 'report' }, { sha256: 'A'.repeat(64) }, { version: 0 }]) {
    await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...payload, ...patch }), rejects('INVALID_ARGUMENT'))
  }
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...payload, round: 2 }), rejects('INVALID_STATE'))
})

test('成果 ID 不能换订单、类型，同一交付槽不能换 ID', async () => {
  const { h, contract } = await fixture()
  const first = evidencePayload()
  await h.write(contract, actors.service2, 'SubmitEvidence', first)
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...first, artifact_id: 'ART-replaced' }), rejects('CONFLICT'))
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...first, kind: 'change_log', version: 2 }), rejects('CONFLICT'))
  const payload = orderPayload()
  payload.task_id = 'TSK-002'
  payload.order_id = 'ORD-002'
  const { order_id: _id, plan_hash: _hash, ...snapshot } = payload
  payload.plan_hash = digest(snapshot)
  await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', payload)
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...first, order_id: 'ORD-002' }), rejects('CONFLICT'))
})

test('清单拒绝缺项、重复、篡改摘要和过时版本', async () => {
  const { h, contract } = await fixture()
  const manifest = await complete(h, contract), order = h.get<Order>('ORDER/ORD-001')
  const variants = [manifest.slice(1), [...manifest, manifest[0]],
    manifest.map((m, i) => i === 0 ? { ...m, sha256: sha('wrong') } : m)]
  for (const invalid of variants) await assert.rejects(validateManifest(session(h), order, invalid, digest(invalid)))
  await assert.rejects(validateManifest(session(h), order, manifest, '0'.repeat(64)), rejects('HASH_MISMATCH'))
  await h.write(contract, actors.service3, 'SubmitEvidence', evidencePayload(items[2], 'chart', 2))
  await assert.rejects(validateManifest(session(h), order, manifest, digest(manifest)), rejects('INVALID_ARGUMENT'))
})

test('只购买清洗时只需要两类交付', async () => {
  const { h, contract } = await fixture(undefined, false)
  await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload([items[0]]))
  const manifest: ManifestItem[] = []
  for (const kind of ['change_log', 'cleaned_table']) {
    const p = evidencePayload(items[0], kind)
    await h.write(contract, actors.service2, 'SubmitEvidence', p)
    manifest.push({ artifact_id: p.artifact_id, version: p.version, sha256: p.sha256 })
  }
  const result = await validateManifest(session(h), h.get('ORDER/ORD-001'), manifest, digest(manifest))
  assert.equal(result.evidence.length, 2)
  await assert.rejects(h.write(contract, actors.service3, 'SubmitEvidence', evidencePayload(items[2])), rejects('FORBIDDEN'))
})

test('重做范围取标记成果及依赖后继，未标记时重做全部', async () => {
  const { h, contract } = await fixture()
  const manifest = await complete(h, contract), order = h.get<Order>('ORDER/ORD-001')
  const validated = await validateManifest(session(h), order, manifest, digest(manifest))
  assert.deepEqual(computeRedoSubtasks(order, validated.evidence,
    [{ decision: 'REJECT', rejected_artifact_ids: ['ART-chart'] }]), ['SUB-003', 'SUB-005'])
  assert.deepEqual(computeRedoSubtasks(order, validated.evidence,
    [{ decision: 'REJECT', rejected_artifact_ids: ['ART-analysis'] }]), ['SUB-002', 'SUB-003', 'SUB-004', 'SUB-005'])
  assert.deepEqual(computeRedoSubtasks(order, validated.evidence,
    [{ decision: 'REJECT' }, { decision: 'REJECT' }]), items.map(i => i.subtask_id))
  assert.throws(() => computeRedoSubtasks(order, validated.evidence,
    [{ decision: 'REJECT', rejected_artifact_ids: ['ART-unknown'] }]), rejects('INVALID_ARGUMENT'))
})

test('第二轮部分重做复用 V1，图表与报告升级 V2', async () => {
  const { h, contract } = await fixture()
  const manifest = await complete(h, contract), order = startRoundTwoFixture(h, manifest)
  await assert.rejects(validateManifest(session(h), order, manifest, digest(manifest)), rejects('INVALID_ARGUMENT'))
  for (const item of [items[2], items[4]]) {
    const p = evidencePayload(item, item.capability === 'report' ? 'report' : 'chart', 2, 2)
    await h.write(contract, actors.service3, 'SubmitEvidence', p)
    const entry = manifest.find(e => e.artifact_id === p.artifact_id)!
    Object.assign(entry, { version: p.version, sha256: p.sha256 })
  }
  const result = await validateManifest(session(h), order, manifest, digest(manifest))
  assert.equal(result.evidence.filter(e => e.round === 1).length, 4)
  assert.equal(result.evidence.filter(e => e.round === 2).length, 2)
  await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', evidencePayload(items[1], 'analysis', 2, 2)), rejects('INVALID_STATE'))
  await assert.rejects(h.write(contract, actors.service3, 'SubmitEvidence', evidencePayload(items[2], 'chart', 3, 1)), rejects('INVALID_STATE'))
})

test('验收中和终态禁止新增存证，但原请求仍可回查重放', async () => {
  for (const status of ['REVIEWING', 'SETTLED', 'REFUNDED'] as const) {
    const { h, contract } = await fixture()
    const p = evidencePayload()
    const original = await h.write(contract, actors.service2, 'SubmitEvidence', p, 'original')
    h.seed('ORDER/ORD-001', { ...h.get<Order>('ORDER/ORD-001'), status })
    await assert.rejects(h.write(contract, actors.service2, 'SubmitEvidence', { ...p, version: 2 }), rejects('INVALID_STATE'))
    assert.deepEqual(await h.write(contract, actors.service2, 'SubmitEvidence', p, 'original'), original)
  }
})
