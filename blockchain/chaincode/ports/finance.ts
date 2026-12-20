import { LedgerSession } from '../common/ledger'
import { ChaincodeError } from '../common/errors'
import { Order } from '../models/order'
import { RefundReason } from '../models/assets'

// 07 在同一 session 中写钱包，并更新传入 order 的托管/退款字段；禁止嵌套提交交易。
export interface FinancePort {
  escrow(session: LedgerSession, order: Order): Promise<void>
  refund(session: LedgerSession, order: Order, reason: RefundReason): Promise<void>
}
const unavailable = async (): Promise<never> => {
  throw new ChaincodeError('DEPENDENCY_UNAVAILABLE', '07 资金模块尚未接入，交易未执行')
}
// 生产默认失败关闭；不存在模拟冻结、模拟退款或自动初始化钱包。
export const unavailableFinance: FinancePort = { escrow: unavailable, refund: unavailable }
