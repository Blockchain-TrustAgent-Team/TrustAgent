import type { Distribution } from '../models/settlement'
import { assertAmount } from './amounts'

/** 将已汇总的金额转换为稳定排序的接口明细，ID 由调用方提供。 */
export function toDistributions(amounts: Readonly<Record<string, number>>, total_amount: number): Distribution[] {
  assertAmount(total_amount)
  let sum = 0
  const result = Object.keys(amounts).sort().map(org_id => {
    if (!org_id) throw new Error('org_id is required')
    const amount = assertAmount(amounts[org_id])
    sum = assertAmount(sum + amount)
    return { org_id, amount }
  })
  if (result.length === 0 || sum !== total_amount) throw new Error('distribution total mismatch')
  return result
}
