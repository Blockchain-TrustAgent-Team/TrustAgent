import type { SubmitOperation } from "../fabric/contract";

import {
    hashRequestPayload,
} from "../storage/request-hash";

import {
    extractBusinessRefs,
    primaryBusinessReference,
} from "../storage/business-refs";


export interface OriginalReceiptExpectation {

    readonly actor_id: string;

    readonly msp_id: string;

    readonly operation: SubmitOperation;

    readonly business_id: string;

    readonly request_hash: string;
}


export interface OriginalBusinessReceipt {

    readonly actor_id: string;

    readonly owner_msp: string;

    readonly operation: SubmitOperation;

    readonly business_id: string;

    readonly request_hash: string;

    readonly tx_id: string;

    readonly created_at: string;

    readonly result: unknown;
}


export class OriginalReceiptError extends Error {

    public constructor(
        public readonly code:
            | "INVALID_ARGUMENT"
            | "INVALID_RECEIPT"
            | "RECEIPT_MISMATCH",
        message: string,
    ) {
        super(message);
        this.name = "OriginalReceiptError";
    }
}


function assertChaincodeJson(
    value: unknown,
    depth = 0,
): void {

    if (depth > 32) {
        throw new OriginalReceiptError(
            "INVALID_ARGUMENT",
            "JSON nesting exceeds limit",
        );
    }

    if (typeof value === "number") {

        if (!Number.isSafeInteger(value)) {
            throw new OriginalReceiptError(
                "INVALID_ARGUMENT",
                "Chaincode requires safe integers",
            );
        }

        return;
    }

    if (typeof value === "string") {

        for (const character of value) {

            const code = character.codePointAt(0)!;

            if (code >= 0xd800 && code <= 0xdfff) {
                throw new OriginalReceiptError(
                    "INVALID_ARGUMENT",
                    "Invalid Unicode character",
                );
            }
        }

        return;
    }

    if (Array.isArray(value)) {

        for (const item of value) {
            assertChaincodeJson(item, depth + 1);
        }

        return;
    }

    if (
        typeof value === "object" &&
        value !== null
    ) {

        for (const item of Object.values(value)) {
            assertChaincodeJson(item, depth + 1);
        }
    }
}


/**
 * 计算与链码兼容的请求摘要。
 *
 * 不改变原有本地幂等摘要算法。
 */
export function hashChaincodeRequest(
    payload: Readonly<Record<string, unknown>>,
): string {

    assertChaincodeJson(payload);

    try {
        return hashRequestPayload(payload);
    } catch {
        throw new OriginalReceiptError(
            "INVALID_ARGUMENT",
            "Invalid chaincode request payload",
        );
    }
}


/**
 * 根据原始请求构造回执校验条件。
 */
export function createReceiptExpectation(
    principal: {
        readonly actor_id: string;
        readonly msp_id: string;
    },
    operation: SubmitOperation,
    payload: Readonly<Record<string, unknown>>,
): OriginalReceiptExpectation {

    const refs = extractBusinessRefs(
        operation,
        payload,
    );

    return Object.freeze({

        actor_id: principal.actor_id,

        msp_id: principal.msp_id,

        operation,

        business_id: primaryBusinessReference(
            operation,
            refs,
        ),

        request_hash: hashChaincodeRequest(
            payload,
        ),
    });
}


/**
 * 验证链码回执属于原始请求。
 *
 * 此处仅验证回执关联关系，
 * 不将回执存在直接解释为交易 VALID。
 */
export function validateOriginalReceipt(
    expected: OriginalReceiptExpectation,
    value: unknown,
): OriginalBusinessReceipt {

    if (
        typeof value !== "object" ||
        value === null ||
        Array.isArray(value)
    ) {
        throw new OriginalReceiptError(
            "INVALID_RECEIPT",
            "Invalid receipt object",
        );
    }

    const object =
        value as Record<string, unknown>;

    for (const field of [
        "actor_id",
        "owner_msp",
        "operation",
        "business_id",
        "request_hash",
        "tx_id",
        "created_at",
    ]) {

        if (
            typeof object[field] !== "string" ||
            !(object[field] as string).trim()
        ) {
            throw new OriginalReceiptError(
                "INVALID_RECEIPT",
                `Missing receipt field: ${field}`,
            );
        }
    }

    if (
        !/^[a-f0-9]{64}$/.test(
            object.tx_id as string,
        ) ||
        !/^[a-f0-9]{64}$/.test(
            object.request_hash as string,
        ) ||
        !Object.hasOwn(object, "result")
    ) {
        throw new OriginalReceiptError(
            "INVALID_RECEIPT",
            "Malformed receipt",
        );
    }

    if (
        object.actor_id !== expected.actor_id ||
        object.owner_msp !== expected.msp_id ||
        object.operation !== expected.operation ||
        object.business_id !== expected.business_id ||
        object.request_hash !== expected.request_hash
    ) {
        throw new OriginalReceiptError(
            "RECEIPT_MISMATCH",
            "Receipt does not match original request",
        );
    }

    return Object.freeze({

        actor_id: expected.actor_id,

        owner_msp: expected.msp_id,

        operation: expected.operation,

        business_id: expected.business_id,

        request_hash: expected.request_hash,

        tx_id: object.tx_id as string,

        created_at: object.created_at as string,

        result: object.result,
    });
}