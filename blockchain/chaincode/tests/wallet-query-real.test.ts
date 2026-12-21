import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TrustAgentContract } from '../contracts/trustagent'
import { Wallet } from '../models/wallet'
import { actors, Harness, rejects } from './harness'

function setup() {
  const h = new Harness(), contract = new TrustAgentContract()
  const buyer: Wallet = { wallet_id: 'USR-001', owner_id: 'USR-001',
    owner_msp: 'Org1MSP', available_balance: 9100, frozen_balance: 900 }
  const org: Wallet = { wallet_id: 'ORG-002', owner_id: 'ORG-002',
    owner_msp: 'Org2MSP', available_balance: 300, frozen_balance: 0 }
  h.seed('WALLET/USR-001', buyer)
  h.seed('WALLET/ORG-002', org)
  return { h, contract, buyer, org }
}

test('buyer reads own wallet and provider or service reads own organization wallet', async () => {
  const { h, contract, buyer, org } = setup()
  const before = h.snapshot()
  assert.deepEqual(await h.query(contract, actors.buyer, 'GetWallet',
    { wallet_id: 'USR-001' }), buyer)
  assert.deepEqual(await h.query(contract, actors.provider2, 'GetWallet',
    { wallet_id: 'ORG-002' }), org)
  assert.deepEqual(await h.query(contract, actors.service2, 'GetWallet',
    { wallet_id: 'ORG-002' }), org)
  assert.equal(h.snapshot(), before)
})

test('other buyer, other organization and platform cannot query a wallet', async () => {
  const { h, contract } = setup()
  for (const [actor, wallet_id] of [
    [actors.otherBuyer, 'USR-001'], [actors.provider3, 'ORG-002'],
    [actors.platform, 'USR-001'], [actors.platform, 'ORG-002'],
  ] as const) {
    await assert.rejects(h.query(contract, actor, 'GetWallet', { wallet_id }), rejects('FORBIDDEN'))
  }
  await assert.rejects(h.query(contract, actors.otherBuyer, 'GetWallet',
    { wallet_id: 'UNKNOWN' }), rejects('FORBIDDEN'))
})

test('wallet lookup validates input and stored ownership', async () => {
  const { h, contract, buyer } = setup()
  await assert.rejects(h.query(contract, actors.buyer, 'GetWallet',
    { wallet_id: 'USR-001', role: 'PLATFORM_SERVICE' }), rejects('INVALID_ARGUMENT'))
  await assert.rejects(h.query(contract, actors.buyer, 'GetWallet',
    { wallet_id: '../ORG-002' }), rejects('INVALID_ARGUMENT'))
  h.seed('WALLET/USR-001', { ...buyer, owner_msp: 'Org2MSP' })
  await assert.rejects(h.query(contract, actors.buyer, 'GetWallet',
    { wallet_id: 'USR-001' }), rejects('INTEGRATION_ERROR'))
  await assert.rejects(h.query(contract, actors.otherBuyer, 'GetWallet',
    { wallet_id: 'USR-002' }), rejects('NOT_FOUND'))
})
