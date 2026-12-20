/**
 * Gateway 交易状态及执行结果公共类型。
 *
 * 状态名称与项目 API 协议保持一致。
 */

export const TRANSACTION_STATUS = {
    PENDING: "PENDING",
    VALID: "VALID",
    INVALID: "INVALID",
    UNKNOWN: "UNKNOWN",
} as const;

export type TransactionStatus =
    typeof TRANSACTION_STATUS[
        keyof typeof TRANSACTION_STATUS
    ];

/**
 * Fabric 交易执行阶段。
 *
 * 用于 Gateway 内部错误定位及恢复处理，
 * 不等同于链上交易验证状态。
 */
export type TransactionPhase =
    | "PROPOSAL"
    | "ENDORSE"
    | "SUBMIT"
    | "COMMIT_STATUS";

/**
 * Gateway 对外提供的交易状态。
 *
 * block_number 使用十进制字符串，
 * 避免 Fabric uint64 转换为 JavaScript number
 * 时产生精度丢失。
 */
export interface TransactionState {
    readonly tx_id: string;
    readonly validation_status: TransactionStatus;
    readonly block_number: string | null;
}

/**
 * Gateway 写操作的统一返回结果。
 */
export interface TransactionResult extends TransactionState {
    readonly business_id: string;
}

/**
 * Gateway 内部保存的交易跟踪信息。
 */
export interface TransactionTrackingRecord
    extends TransactionState {

    readonly operation: string;
    readonly actor_id: string;
    readonly msp_id: string;

    readonly business_id: string | null;
    readonly idempotency_key: string;

    readonly phase: TransactionPhase;

    readonly created_at: string;
    readonly updated_at: string;
}

/**
 * 只有明确 VALID 或 INVALID 才属于
 * 已确认的最终交易验证结果。
 */
export function isFinalTransactionStatus(
    status: TransactionStatus,
): boolean {
    return (
        status === TRANSACTION_STATUS.VALID ||
        status === TRANSACTION_STATUS.INVALID
    );
}

/**
 * 只有 VALID 才允许作为业务成功依据。
 */
export function isValidTransaction(
    state: TransactionState,
): boolean {
    return (
        state.validation_status ===
        TRANSACTION_STATUS.VALID
    );
}