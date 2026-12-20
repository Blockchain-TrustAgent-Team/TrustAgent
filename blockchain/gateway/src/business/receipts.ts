import {
    GatewayHttpError,
} from "../http/errors";

import {
    requireBusinessId,
} from "./identifiers";

import type {
    BusinessTransactionDetails,
    BusinessWriteOperation,
} from "../types/business";

import {
    findBusinessWriteOperation,
} from "./operations";

import type {
    TransactionState,
} from "../types/transaction";


import {
    parseOriginalRecoveryResult,
} from "./receipt-response";

const TX_ID_PATTERN =
    /^[a-f0-9]{64}$/;

const BLOCK_NUMBER_PATTERN =
    /^(0|[1-9][0-9]*)$/;

const MAX_UINT64 =
    18446744073709551615n;


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


function requireResponseObject(
    value: unknown,
): Record<string, unknown> {

    if (
        value === null ||
        typeof value !== "object" ||
        Array.isArray(value)
    ) {

        return invalidResponse();
    }

    return value as Record<string, unknown>;
}


function requireTransactionId(
    value: unknown,
): string {

    if (
        typeof value !== "string" ||
        !TX_ID_PATTERN.test(value)
    ) {

        return invalidResponse();
    }

    return value;
}


function requireBlockNumber(
    value: unknown,
): string | null {

    if (value === null) {

        return null;
    }

    if (
        typeof value !== "string" ||
        !BLOCK_NUMBER_PATTERN.test(value) ||
        value.length > 20
    ) {

        return invalidResponse();
    }

    if (BigInt(value) > MAX_UINT64) {

        return invalidResponse();
    }

    return value;
}


function requireValidationCode(
    value: unknown,
): number | null {

    if (value === null) {

        return null;
    }

    if (
        typeof value !== "number" ||
        !Number.isInteger(value) ||
        value < 0 ||
        value > 255
    ) {

        return invalidResponse();
    }

    return value;
}


function requireTransactionStatus(
    value: unknown,
): TransactionState["validation_status"] {

    switch (value) {

        case "PENDING":

        case "VALID":

        case "INVALID":

        case "UNKNOWN":

            return value;

        default:

            return invalidResponse();
    }
}


/**
 * 从已经验证的业务请求中提取内部追踪 ID。
 *
 * 不依赖链码响应自行声明的业务对象。
 */

export function extractBusinessId(

    operation: BusinessWriteOperation,

    payload: Readonly<Record<string, unknown>>,

): string {

    const definition =
        findBusinessWriteOperation(operation);

    if (!definition) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return requireBusinessId(

        payload[definition.business_id_field],
    );
}


/**
 * 校验交易状态与 Fabric 验证码之间的一致性。
 *
 * Fabric:
 * 0   = VALID
 * 254 = NOT_VALIDATED
 */

function assertConsistentState(

    status: TransactionState["validation_status"],

    validationCode: number | null,

    blockNumber: string | null,

): void {

    switch (status) {

        case "VALID":

            if (
                validationCode !== 0 ||
                blockNumber === null
            ) {

                return invalidResponse();
            }

            return;

        case "INVALID":

            if (
                validationCode === null ||
                validationCode === 0 ||
                validationCode === 254 ||
                blockNumber === null
            ) {

                return invalidResponse();
            }

            return;

        case "PENDING":

            if (
                validationCode !== null ||
                blockNumber !== null
            ) {

                return invalidResponse();
            }

            return;

        case "UNKNOWN":

            if (
                validationCode !== null &&
                validationCode !== 254
            ) {

                return invalidResponse();
            }

            return;
    }
}


/**
 * 将独立签名服务返回的交易状态
 * 转换为内部业务交易详情。
 *
 * raw_result 仅供内部适配使用，
 * 不直接暴露给 HTTP 调用方。
 */

export function parseBusinessReceipt(

    operation: BusinessWriteOperation,

    payload: Readonly<Record<string, unknown>>,

    response: unknown,

): BusinessTransactionDetails {

    const businessId = extractBusinessId(

        operation,

        payload,
    );

    const object =
        requireResponseObject(response);

    const txId = requireTransactionId(
        object.tx_id,
    );

    const status = requireTransactionStatus(
        object.validation_status,
    );

    const blockNumber = requireBlockNumber(
        object.block_number,
    );

    const validationCode = requireValidationCode(
        object.validation_code,
    );

    assertConsistentState(

        status,

        validationCode,

        blockNumber,
    );

    if (
        Object.prototype.hasOwnProperty.call(
            object,
            "business_id",
        ) &&
        object.business_id !== businessId
    ) {

        return invalidResponse();
    }

    return Object.freeze({

        operation,

        business_id: businessId,

        tx_id: txId,

        validation_status: status,

        validation_code: validationCode,

        block_number: blockNumber,

        raw_result: object.result ?? null,

        original_receipt: parseOriginalRecoveryResult(
            businessId,
            object.original_receipt,
        ),
    });
}