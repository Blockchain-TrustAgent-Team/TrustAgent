import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { spawnSync } from 'node:child_process'
import 'reflect-metadata'
import { canonical, digest, parseObject } from '../common/json'
import { LedgerSession } from '../common/ledger'
import { caller } from '../common/identity'
import { TrustAgentContract } from '../contracts/trustagent'
import { actors, fixture, Harness, orderPayload, rejects } from './harness'

const repo = resolve(__dirname, '../../../..')

test('与后端 Python digest 对中文、转义、数字键和整数边界完全一致', () => {
  const vectors = JSON.parse(readFileSync(resolve(__dirname, '../../tests/fixtures/hash-vectors.json'), 'utf8')) as { name: string; value: unknown }[]
  const python = process.env.TRUSTAGENT_TEST_PYTHON || 'python'
  const run = spawnSync(python, ['-c',
    'import json,sys; from backend.app.domain.common import digest; values=json.loads(sys.stdin.buffer.read().decode("utf-8")); print(json.dumps([digest(v["value"]) for v in values]))'],
  { cwd: repo, input: JSON.stringify(vectors), encoding: 'utf8', timeout: 15000 })
  assert.equal(run.status, 0, `Python 摘要验证失败（可设置 TRUSTAGENT_TEST_PYTHON）：${run.error ?? run.stderr}`)
  const expected = JSON.parse(run.stdout) as string[]
  vectors.forEach((vector, i) => assert.equal(digest(vector.value), expected[i], vector.name))
})

test('仓库订单和清单快照的既有摘要保持兼容', () => {
  const order = JSON.parse(readFileSync(resolve(repo, 'docs/examples/order.json'), 'utf8'))
  const selected = Object.fromEntries(['task_id', 'task_revision', 'plan_id', 'input_hashes',
    'requirements_hash', 'items', 'total_amount'].map(key => [key, order[key]]))
  assert.equal(digest(selected), order.plan_hash)
  const review = JSON.parse(readFileSync(resolve(repo, 'docs/examples/review.json'), 'utf8'))
  assert.equal(digest(review.manifest), review.artifact_manifest_hash)
})

test('规范 JSON 拒绝非整数、非 JSON 值和不完整 Unicode，保留数组顺序', () => {
  assert.equal(canonical({ '2': 2, '10': 10 }), '{"10":10,"2":2}')
  assert.notEqual(digest([1, 2]), digest([2, 1]))
  assert.equal(digest({ b: 2, a: 1 }), digest({ a: 1, b: 2 }))
  for (const value of [1.1, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1, undefined, '\ud800', new Date()]) {
    assert.throws(() => canonical(value), rejects('INVALID_ARGUMENT'))
  }
  assert.throws(() => parseObject('{broken'), rejects('INVALID_ARGUMENT'))
  assert.throws(() => parseObject('[]'), rejects('INVALID_ARGUMENT'))
  assert.throws(() => parseObject(JSON.stringify({ data: 'a'.repeat(262144) })), rejects('INVALID_ARGUMENT'))
})

test('共享 session 能看到待写值，但底层 Fabric 模拟读取仍是已提交值', async () => {
  const h = new Harness()
  h.seed('TEST-STATE', { value: 1 })
  const tx = h.begin(actors.platform), s = new LedgerSession(tx.ctx, caller(tx.ctx))
  assert.deepEqual(await s.get('TEST-STATE'), { value: 1 })
  s.put('TEST-STATE', { value: 2 })
  assert.deepEqual(await s.get('TEST-STATE'), { value: 2 })
  assert.deepEqual(JSON.parse(Buffer.from(await tx.ctx.stub.getState('TEST-STATE')).toString()), { value: 1 })
  await s.flush()
  assert.deepEqual(h.get('TEST-STATE'), { value: 1 })
  tx.commit()
  assert.deepEqual(h.get('TEST-STATE'), { value: 2 })
})

test('共享状态在任意写入前验证可序列化性，多个动作只生成一个事件', async () => {
  const h = new Harness(), bad = h.begin(actors.platform), badSession = new LedgerSession(bad.ctx, caller(bad.ctx))
  badSession.put('A', { a: 1 })
  badSession.put('B', { invalid: undefined })
  await assert.rejects(badSession.flush(), rejects('INVALID_ARGUMENT'))
  assert.equal(bad.writes.size, 0)
  const good = h.begin(actors.platform), s = new LedgerSession(good.ctx, caller(good.ctx))
  s.action('FIRST', { n: 1 }, 'ORD-test')
  s.action('SECOND', { n: 2 }, 'ORD-test')
  await s.flush()
  assert.equal(good.events.length, 1)
  assert.equal(good.writes.size, 1)
})

test('只读方法与写方法的 Fabric 元数据和参数个数正确', () => {
  const metadata = Reflect.getMetadata('fabric:transactions', TrustAgentContract.prototype) as {
    name: string; tag: string[]; parameters: { name: string }[];
  }[]
  assert.equal(metadata.length, 21)
  const writes = metadata.filter(m => m.tag.includes('SUBMIT'))
  assert.deepEqual(writes.map(m => m.name), ['InitializeFinance', 'RegisterAgent', 'RetireAgent', 'UpdateAgentPrice', 'CreateOrderAndEscrow',
    'SubmitEvidence', 'RecordFailure', 'StartReview', 'SubmitVote'])
  for (const method of writes) assert.deepEqual(method.parameters.map(p => p.name), ['payload_json', 'idempotency_key'])
  for (const method of metadata.filter(m => m.name !== 'GetCallerMSP' && m.tag.includes('EVALUATE'))) {
    assert.deepEqual(method.parameters.map(p => p.name), ['query_json'])
  }
})

test('进程重启后的新合约实例能通过原幂等键及业务键恢复', async () => {
  const { h, contract } = await fixture()
  // 已经提交，但调用方没有保存返回值；新实例没有任何内存去重缓存。
  const recovered = new TrustAgentContract()
  const receipt = await h.write(recovered, actors.buyer, 'CreateOrderAndEscrow', orderPayload(), 'confirm')
  assert.equal(receipt.tx_id, (await h.query<{ escrow_tx_id: string }>(contract, actors.buyer,
    'GetOrderByTask', { task_id: 'TSK-001' })).escrow_tx_id)
})

test('标识中的账本分隔符和请求体自报买家被拒绝', async () => {
  const { h, contract } = await fixture(undefined, false)
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow',
    { ...orderPayload(), order_id: '../ORDER/other' }), rejects('INVALID_ARGUMENT'))
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow',
    { ...orderPayload(), user_id: 'USR-other' }), rejects('INVALID_ARGUMENT'))
})
