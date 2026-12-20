import {
    GatewayHttpError,
} from "../http/errors";

import type {
    OriginalRecoveryResult,
} from "./original-recovery";


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


function validTransactionId(
    value: unknown,
): value is string {

    return (
        typeof value === "string" &&
        /^[a-f0-9]{64}$/.test(value)
    );
}


function validBlockNumber(
    value: unknown,
): value is string {

    return (
        typeof value === "string" &&
        /^(0|[1-9][0-9]{0,19})$/.test(value) &&
        BigInt(value) <= 18446744073709551615n
    );
}


/**
 * 校验 Signer 返回的原始业务回执恢复结果。
 *
 * 不允许该结果覆盖本次提交交易的验证状态。
 */
export function parseOriginalRecoveryResult(
    businessId: string,
    value: unknown,
): OriginalRecoveryResult | null {

    if (value === undefined || value === null) {

        return null;
    }

    if (
        typeof value !== "object" ||
        Array.isArray(value)
    ) {

        return invalidResponse();
    }

    const object =
        value as Record<string, unknown>;

    if (
        object.business_id !== businessId ||
        object.automatic_resubmit_allowed !== false
    ) {

        return invalidResponse();
    }

    const status = object.recovery_status;

    const txId = object.original_tx_id;

    if (
        txId !== null &&
        !validTransactionId(txId)
    ) {

        return invalidResponse();
    }

    switch (status) {

        case "CONFIRMED":

            if (
                !validTransactionId(txId) ||
                object.validation_status !== "VALID" ||
                !validBlockNumber(object.block_number)
            ) {

                return invalidResponse();
            }

            return Object.freeze({

                recovery_status: "CONFIRMED",

                business_id: businessId,

                original_tx_id: txId,

                validation_status: "VALID",

                block_number: object.block_number,

                automatic_resubmit_allowed: false,
            });

        case "UNCONFIRMED":

        case "INCONSISTENT":

            if (
                object.validation_status !== "UNKNOWN" ||
                object.block_number !== null
            ) {

                return invalidResponse();
            }

            return Object.freeze({

                recovery_status: status,

                business_id: businessId,

                original_tx_id: txId,

                validation_status: "UNKNOWN",

                block_number: null,

                automatic_resubmit_allowed: false,
            });

        default:

            return invalidResponse();
    }
}