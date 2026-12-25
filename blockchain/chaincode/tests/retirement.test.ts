import assert from 'node:assert/strict'
import test from 'node:test'
import { actors, fixture, items, orderPayload, rejects } from './harness'
import { Agent } from '../models/assets'
import { Order } from '../models/order'

test('retirement preserves agent and order history, rejects other organization and new orders', async () => {
  const { h, contract } = await fixture(undefined, false)
  await assert.rejects(h.write(contract, actors.provider3, 'RetireAgent', {agent_id:'AGT-001'}), rejects('FORBIDDEN'))
  const first = await h.write(contract, actors.provider2, 'RetireAgent', {agent_id:'AGT-001'}, 'retire-one')
  const again = await h.write(contract, actors.provider2, 'RetireAgent', {agent_id:'AGT-001'}, 'retire-one')
  assert.equal(again.tx_id, first.tx_id)
  assert.equal(h.get<Agent>('AGENT/AGT-001').status, 'RETIRED')
  assert.equal(h.get<Agent>('AGENT/AGT-001').retirement_tx_id, first.tx_id)
  await assert.rejects(h.write(contract, actors.provider2, 'UpdateAgentPrice', {agent_id:'AGT-001',price:2}), rejects('INVALID_STATE'))
  await assert.rejects(h.write(contract, actors.buyer, 'CreateOrderAndEscrow', orderPayload()), rejects('INVALID_STATE'))
  await h.write(contract, actors.provider2, 'RegisterAgent', {agent_id:'AGT-new',name:'New clean',capabilities:['data_cleaning'],price:100,service_key:'demo-data_cleaning'})
  const payload = orderPayload(items.map(i => i.agent_id === 'AGT-001' ? {...i,agent_id:'AGT-new'} : i))
  await h.write(contract, actors.buyer, 'CreateOrderAndEscrow', payload)
  assert.equal(h.get<Agent>('AGENT/AGT-001').status,'RETIRED')
  assert.equal(h.get<Order>('ORDER/ORD-001').items[0].agent_id,'AGT-new')
})

for (const status of ['ESCROWED','REVIEWING','REVISING'] as const) {
  test(`cannot retire an agent used by a ${status} order`, async () => {
    const {h,contract} = await fixture()
    h.seed('ORDER/ORD-001',{...h.get<Order>('ORDER/ORD-001'),status})
    const before = h.snapshot()
    await assert.rejects(h.write(contract,actors.provider2,'RetireAgent',{agent_id:'AGT-001'}),rejects('INVALID_STATE'))
    assert.equal(h.snapshot(),before)
  })
}

for (const status of ['SETTLED','REFUNDED'] as const) {
  test(`a ${status} order retains original agent after retirement`, async () => {
    const {h,contract} = await fixture()
    const order={...h.get<Order>('ORDER/ORD-001'),status,escrow_amount:0}
    h.seed('ORDER/ORD-001',order)
    await h.write(contract,actors.provider2,'RetireAgent',{agent_id:'AGT-001'})
    assert.deepEqual(h.get<Order>('ORDER/ORD-001'),order)
    assert.equal(h.get<Agent>('AGENT/AGT-001').status,'RETIRED')
  })
}
