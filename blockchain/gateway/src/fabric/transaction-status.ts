/**
 * Fabric 交易状态恢复模块。
 *
 * 用于处理 Gateway 提交超时、
 * 进程重启及历史交易状态查询。
 *
 * 查询不到交易不代表交易失败，
 * 不允许据此自动重新提交或退款。
 */

import type {
    FabricConnection,
} from "./connection";

import {
    TRANSACTION_STATUS,
    type TransactionState,
} from "../types/transaction";

import {
    getLedgerTransaction,
    validateTransactionId,
    LedgerQueryError,
} from "./ledger-query";


/**
 * 恢复查询的内部结果。
 *
 * source 表示状态的实际证据来源。
 * cause 仅用于内部诊断。
 */
export interface RecoveredTransactionState
    extends TransactionState {

    readonly validation_code: number | null;

    readonly source:
        | "LEDGER"
        | "UNCONFIRMED";

    readonly cause?: unknown;
}


/**
 * 根据交易 ID 查询真实账本状态。
 *
 * 该方法不需要原始 Proposal、
 * EndorsedTransaction 或 SubmittedTransaction 对象。
 *
 * 因此适用于 Gateway 进程重启后的恢复。
 */
export async function recoverTransactionStatus(
    connection: FabricConnection,
    txId: string,
): Promise<RecoveredTransactionState> {

    // 参数错误必须明确拒绝，
    // 不能被转换成 UNKNOWN。
    validateTransactionId(txId);

    try {

        const transaction =
            await getLedgerTransaction(

                connection,

                txId,
            );

        return Object.freeze({

            tx_id:
                transaction.tx_id,

            validation_status:
                transaction.validation_status,

            block_number:
                transaction.block_number,

            validation_code:
                transaction.validation_code,

            source:
                "LEDGER" as const,
        });

    } catch (error) {

        if (
            error instanceof LedgerQueryError &&
            error.code === "INVALID_ARGUMENT"
        ) {

            throw error;
        }

        return Object.freeze({

            tx_id:
                txId,

            validation_status:
                TRANSACTION_STATUS.UNKNOWN,

            block_number:
                null,

            validation_code:
                null,

            source:
                "UNCONFIRMED" as const,

            cause:
                error,
        });
    }
}