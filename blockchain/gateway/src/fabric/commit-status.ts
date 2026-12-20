/**
 * Fabric 交易提交状态确认。
 *
 * 只有 SDK 明确返回的账本验证结果，
 * 才能转换为 VALID 或 INVALID。
 *
 * 超时、网络异常及无法解析的响应均为 UNKNOWN。
 */

import {
    TRANSACTION_STATUS,
    type TransactionState,
} from "../types/transaction";

import {
    mapLedgerValidationCode,
} from "./ledger-query";


/**
 * Fabric SDK 提交状态对象的最小接口。
 */
export interface CommitStatusSource {

    getTransactionId(): string;

    getStatus(): Promise<{
        readonly transactionId: string;
        readonly blockNumber: bigint;
        readonly code: number;
        readonly successful: boolean;
    }>;
}


/**
 * 内部交易状态确认结果。
 *
 * validation_code 为 Fabric 原始验证代码。
 * cause 仅供内部诊断，不得直接返回给 HTTP 调用者。
 */
export interface CommitConfirmation
    extends TransactionState {

    readonly validation_code: number | null;

    readonly cause?: unknown;
}


/**
 * 创建尚未确认的交易状态。
 */
export function pendingTransaction(
    txId: string,
): TransactionState {

    return Object.freeze({

        tx_id: txId,

        validation_status:
            TRANSACTION_STATUS.PENDING,

        block_number: null,
    });
}


/**
 * 创建无法确认的交易状态。
 */
export function unknownTransaction(
    txId: string,
    cause?: unknown,
): CommitConfirmation {

    return Object.freeze({

        tx_id: txId,

        validation_status:
            TRANSACTION_STATUS.UNKNOWN,

        block_number: null,

        validation_code: null,

        cause,
    });
}


/**
 * 等待 Fabric 交易验证结果。
 *
 * 不自动重试提交交易。
 * 状态确认失败不代表交易执行失败。
 */
export async function confirmCommit(
    source: CommitStatusSource,
): Promise<CommitConfirmation> {

    const txId = source.getTransactionId();

    try {

        const status = await source.getStatus();

        if (status.transactionId !== txId) {

            throw new Error(
                "Commit status transaction ID mismatch",
            );
        }

        if (
            typeof status.blockNumber !== "bigint" ||
            status.blockNumber < 0n ||
            status.blockNumber > 18446744073709551615n
        ) {

            throw new Error(
                "Invalid commit block number",
            );
        }

        if (
            !Number.isInteger(status.code) ||
            status.code < 0 ||
            status.code > 255 ||
            typeof status.successful !== "boolean"
        ) {

            throw new Error(
                "Invalid transaction validation status",
            );
        }

        // Fabric TxValidationCode:
        // VALID = 0
        // NOT_VALIDATED = 254
        // INVALID_OTHER_REASON = 255

        if (
            status.successful !== (status.code === 0)
        ) {

            throw new Error(
                "Inconsistent transaction validation status",
            );
        }

        const validationStatus =
            mapLedgerValidationCode(status.code);

        if (
            validationStatus ===
                TRANSACTION_STATUS.UNKNOWN
        ) {
            return unknownTransaction(txId);
        }

        return Object.freeze({

            tx_id: txId,

            validation_status:
                validationStatus,

            block_number:
                status.blockNumber.toString(10),

            validation_code: status.code,
        });

    } catch (error) {

        return unknownTransaction(

            txId,

            error,
        );
    }
}