import type {
    TransactionState,
} from "../types/transaction";

import {
    validateOriginalReceipt,
    type OriginalReceiptExpectation,
} from "./original-receipt";


export type OriginalRecoveryStatus =
    | "CONFIRMED"
    | "UNCONFIRMED"
    | "INCONSISTENT";


export interface OriginalRecoveryResult {

    readonly recovery_status:
        OriginalRecoveryStatus;

    readonly business_id: string;

    readonly original_tx_id: string | null;

    readonly validation_status:
        TransactionState["validation_status"];

    readonly block_number: string | null;

    readonly automatic_resubmit_allowed: false;
}


export type ReceiptLookup =
    () => Promise<unknown>;


export type OriginalTransactionLookup = (
    txId: string,
) => Promise<TransactionState>;


function unconfirmed(
    businessId: string,
    txId: string | null = null,
): OriginalRecoveryResult {

    return Object.freeze({

        recovery_status: "UNCONFIRMED",

        business_id: businessId,

        original_tx_id: txId,

        validation_status: "UNKNOWN",

        block_number: null,

        automatic_resubmit_allowed: false,
    });
}


function inconsistent(
    businessId: string,
    txId: string | null = null,
): OriginalRecoveryResult {

    return Object.freeze({

        recovery_status: "INCONSISTENT",

        business_id: businessId,

        original_tx_id: txId,

        validation_status: "UNKNOWN",

        block_number: null,

        automatic_resubmit_allowed: false,
    });
}


/**
 * 查询并确认原始业务交易。
 *
 * 只允许查询，不提供任何重新提交入口。
 */
export async function recoverOriginalTransaction(
    expected: OriginalReceiptExpectation,
    lookupReceipt: ReceiptLookup,
    lookupTransaction: OriginalTransactionLookup,
): Promise<OriginalRecoveryResult> {

    let rawReceipt: unknown;

    try {

        rawReceipt = await lookupReceipt();

    } catch {

        return unconfirmed(
            expected.business_id,
        );
    }

    let receipt;

    try {

        receipt = validateOriginalReceipt(
            expected,
            rawReceipt,
        );

    } catch {

        return inconsistent(
            expected.business_id,
        );
    }

    let state: TransactionState;

    try {

        state = await lookupTransaction(
            receipt.tx_id,
        );

    } catch {

        return unconfirmed(
            expected.business_id,
            receipt.tx_id,
        );
    }

    if (state.tx_id !== receipt.tx_id) {

        return inconsistent(
            expected.business_id,
            receipt.tx_id,
        );
    }

    if (state.validation_status === "INVALID") {

        return inconsistent(
            expected.business_id,
            receipt.tx_id,
        );
    }

    if (state.validation_status !== "VALID") {

        return unconfirmed(
            expected.business_id,
            receipt.tx_id,
        );
    }

    if (
        typeof state.block_number !== "string" ||
        !/^(0|[1-9][0-9]*)$/.test(
            state.block_number,
        ) ||
        BigInt(state.block_number) >
            18446744073709551615n
    ) {

        return inconsistent(
            expected.business_id,
            receipt.tx_id,
        );
    }

    return Object.freeze({

        recovery_status: "CONFIRMED",

        business_id: expected.business_id,

        original_tx_id: receipt.tx_id,

        validation_status: "VALID",

        block_number: state.block_number,

        automatic_resubmit_allowed: false,
    });
}