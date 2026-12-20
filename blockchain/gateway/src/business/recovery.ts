import type {

    BusinessTransactionReceipt,

} from "../types/business";

import {

    GatewayHttpError,

} from "../http/errors";


export const RECOVERY_ACTION = {

    VERIFY_BUSINESS_RESULT:
        "VERIFY_BUSINESS_RESULT",

    WAIT_FOR_CONFIRMATION:
        "WAIT_FOR_CONFIRMATION",

    QUERY_ORIGINAL_TRANSACTION:
        "QUERY_ORIGINAL_TRANSACTION",

    RECORD_TRANSACTION_FAILURE:
        "RECORD_TRANSACTION_FAILURE",

} as const;


export type RecoveryAction =

    typeof RECOVERY_ACTION[
        keyof typeof RECOVERY_ACTION
    ];


export interface BusinessRecoveryDecision {

    readonly action: RecoveryAction;

    readonly tx_id: string;

    readonly business_id: string;

    readonly transaction_final: boolean;

    readonly transaction_valid: boolean;

    readonly automatic_resubmit_allowed: false;
}


/**
 * 根据已确认的交易回执决定后续恢复动作。
 *
 * 本函数只生成恢复决策，
 * 不执行任何网络请求或链上交易。
 */

export function decideBusinessRecovery(

    receipt: BusinessTransactionReceipt,

): BusinessRecoveryDecision {

    let action: RecoveryAction;

    let final: boolean;

    let valid: boolean;

    switch (receipt.validation_status) {

        case "VALID":

            action =
                RECOVERY_ACTION.VERIFY_BUSINESS_RESULT;

            final = true;

            valid = true;

            break;

        case "INVALID":

            action =
                RECOVERY_ACTION.RECORD_TRANSACTION_FAILURE;

            final = true;

            valid = false;

            break;

        case "PENDING":

            action =
                RECOVERY_ACTION.WAIT_FOR_CONFIRMATION;

            final = false;

            valid = false;

            break;

        case "UNKNOWN":

            action =
                RECOVERY_ACTION.QUERY_ORIGINAL_TRANSACTION;

            final = false;

            valid = false;

            break;
    }

    return Object.freeze({

        action,

        tx_id: receipt.tx_id,

        business_id: receipt.business_id,

        transaction_final: final,

        transaction_valid: valid,

        automatic_resubmit_allowed: false,
    });
}


/**
 * 防止交易恢复过程中误用其他交易的查询结果。
 *
 * 已经确认的终态不允许被后续结果覆盖。
 *
 * UNKNOWN -> PENDING 不作为恢复进展接受，
 * 因为它没有提供新的确定性证据。
 */

export function assertRecoveryTransition(

    previous: BusinessTransactionReceipt,

    next: BusinessTransactionReceipt,

): void {

    if (
        previous.tx_id !== next.tx_id ||
        previous.business_id !== next.business_id
    ) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
        );
    }

    const previousFinal =

        previous.validation_status === "VALID" ||

        previous.validation_status === "INVALID";

    if (previousFinal) {

        if (
            previous.validation_status !==
                next.validation_status ||

            previous.block_number !==
                next.block_number
        ) {

            throw new GatewayHttpError(
                "SERVICE_UNAVAILABLE",
            );
        }

        return;
    }

    if (
        previous.validation_status === "UNKNOWN" &&
        next.validation_status === "PENDING"
    ) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
        );
    }
}