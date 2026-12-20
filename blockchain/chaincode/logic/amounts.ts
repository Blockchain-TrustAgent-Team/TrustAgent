import type { Order, OrderItem, OrderStatus } from '../models/order'

import type { Balances } from '../models/wallet'
export type { Balances } from '../models/wallet'

type FundingOrder = Pick<Order, 'status' | 'total_amount' | 'escrow_amount' | 'items'>

export function assertAmount(value: number): number {
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new Error('amount must be a non-negative safe integer')
  }
  return value
}

function add(left: number, right: number): number {
  return assertAmount(assertAmount(left) + assertAmount(right))
}

function subtract(left: number, right: number): number {
  if (assertAmount(left) < assertAmount(right)) throw new Error('insufficient balance')
  return assertAmount(left - right)
}

function checkedBalances(balances: Balances): Balances {
  return {
    available_balance: assertAmount(balances.available_balance),
    frozen_balance: assertAmount(balances.frozen_balance),
  }
}

export function sumOrderItems(items: readonly Pick<OrderItem, 'price'>[]): number {
  if (items.length === 0) throw new Error('order requires at least one item')
  return items.reduce((total, item) => add(total, item.price), 0)
}

export function aggregateDistributions(
  items: readonly Pick<OrderItem, 'org_id' | 'price'>[],
): Record<string, number> {
  const result: Record<string, number> = Object.create(null)
  for (const item of items) {
    if (!item.org_id) throw new Error('org_id is required')
    result[item.org_id] = add(result[item.org_id] ?? 0, item.price)
  }
  return result
}

export function prepareEscrow(
  buyer: Balances,
  items: readonly Pick<OrderItem, 'price'>[],
  totalAmount: number,
): { buyer: Balances; escrow_amount: number } {
  const current = checkedBalances(buyer)
  if (assertAmount(totalAmount) !== sumOrderItems(items)) throw new Error('order total mismatch')
  return {
    buyer: {
      available_balance: subtract(current.available_balance, totalAmount),
      frozen_balance: add(current.frozen_balance, totalAmount),
    },
    escrow_amount: totalAmount,
  }
}

function requireFunded(order: FundingOrder, allowed: readonly OrderStatus[]): number {
  if (!allowed.includes(order.status)) throw new Error('order is not eligible for funds transfer')
  const total = assertAmount(order.total_amount)
  if (total === 0 || assertAmount(order.escrow_amount) !== total || sumOrderItems(order.items) !== total) {
    throw new Error('escrow does not match locked order total')
  }
  return total
}

export function prepareSettlement(
  order: FundingOrder,
  buyer: Balances,
  providers: Readonly<Record<string, Balances>>,
): {
  buyer: Balances
  providers: Record<string, Balances>
  distributions: Record<string, number>
  escrow_amount: 0
} {
  const amount = requireFunded(order, ['REVIEWING'])
  const currentBuyer = checkedBalances(buyer)
  const distributions = aggregateDistributions(order.items)
  const nextProviders: Record<string, Balances> = Object.create(null)
  for (const [orgId, share] of Object.entries(distributions)) {
    if (!Object.hasOwn(providers, orgId)) throw new Error('provider wallet is missing')
    const current = checkedBalances(providers[orgId])
    nextProviders[orgId] = {
      available_balance: add(current.available_balance, share),
      frozen_balance: current.frozen_balance,
    }
  }
  return {
    buyer: {
      available_balance: currentBuyer.available_balance,
      frozen_balance: subtract(currentBuyer.frozen_balance, amount),
    },
    providers: nextProviders,
    distributions,
    escrow_amount: 0,
  }
}

export function prepareRefund(
  order: FundingOrder,
  buyer: Balances,
): { buyer: Balances; escrow_amount: 0 } {
  const amount = requireFunded(order, ['ESCROWED', 'REVIEWING', 'REVISING'])
  const current = checkedBalances(buyer)
  return {
    buyer: {
      available_balance: add(current.available_balance, amount),
      frozen_balance: subtract(current.frozen_balance, amount),
    },
    escrow_amount: 0,
  }
}
