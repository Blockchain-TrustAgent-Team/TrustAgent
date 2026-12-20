/**
 * Gateway Router 与独立签名实例的内部通信协议。
 *
 * 内部请求不允许指定证书路径、私钥路径、
 * Peer 地址、角色或 MSP。
 */

import {
    EVALUATE_OPERATIONS,
    isEvaluateOperation,
    isSubmitOperation,
    type EvaluateOperation,
    type SubmitOperation,
} from "../fabric/contract";

import {
    LEDGER_OPERATIONS,
    type LedgerOperation,
} from "../auth/permissions";

import type {
    TransactionState,
} from "../types/transaction";


import type {
    BusinessRefs,
} from "../storage/business-refs";

import type {
    OriginalRecoveryResult,
} from "../business/original-recovery";

export const SIGNER_PROTOCOL_VERSION = 1;

export const MAX_SIGNER_BODY_BYTES =
    512 * 1024;

export const MAX_SIGNER_PAYLOAD_BYTES =
    256 * 1024;


export type SignerRequestKind =
    | "EVALUATE"
    | "SUBMIT"
    | "LEDGER";


export interface SignerRequestBase {

    readonly protocol_version: 1;

    readonly request_id: string;

    readonly actor_id: string;
}


export interface SignerEvaluateRequest
    extends SignerRequestBase {

    readonly kind: "EVALUATE";

    readonly operation: EvaluateOperation;

    readonly payload:
        Readonly<Record<string, unknown>>;
}


export interface SignerSubmitRequest
    extends SignerRequestBase {

    readonly kind: "SUBMIT";

    readonly operation: SubmitOperation;

    readonly payload:
        Readonly<Record<string, unknown>>;

    readonly idempotency_key: string;
}


export interface SignerLedgerRequest
    extends SignerRequestBase {

    readonly kind: "LEDGER";

    readonly operation: LedgerOperation;

    readonly payload:
        Readonly<Record<string, unknown>>;
}


export type SignerRequest =
    | SignerEvaluateRequest
    | SignerSubmitRequest
    | SignerLedgerRequest;


/**
 * 交易提交结果。
 *
 * 只有 validation_status 为 VALID 时，
 * result 才可以作为已确认的业务结果使用。
 */
export interface SignerSubmissionResult
    extends TransactionState {

    readonly validation_code: number | null;

    readonly result: unknown;

    readonly business_id?: string | null;

    readonly business_refs?: BusinessRefs;

    readonly original_receipt?: OriginalRecoveryResult | null;
}


export interface SignerSuccessResponse {

    readonly protocol_version: 1;

    readonly request_id: string;

    readonly ok: true;

    readonly data: unknown;
}


export interface SignerFailureResponse {

    readonly protocol_version: 1;

    readonly request_id: string;

    readonly ok: false;

    readonly error: {

        readonly code: string;

        readonly message: string;

        readonly tx_id: string | null;
    };
}


export type SignerResponse =
    | SignerSuccessResponse
    | SignerFailureResponse;


export class SignerProtocolError extends Error {

    public readonly code =
        "INVALID_SIGNER_REQUEST";

    public constructor(message: string) {

        super(message);

        this.name = "SignerProtocolError";
    }
}


function invalid(
    message: string,
): never {

    throw new SignerProtocolError(message);
}


function isObject(
    value: unknown,
): value is Record<string, unknown> {

    return (

        typeof value === "object" &&

        value !== null &&

        !Array.isArray(value)
    );
}


function assertExactKeys(
    object: Record<string, unknown>,
    allowed: readonly string[],
): void {

    const keys = Object.keys(object);

    if (
        keys.length !== allowed.length ||
        keys.some(
            key => !allowed.includes(key),
        )
    ) {

        invalid("内部请求包含缺失或未声明字段");
    }
}


/**
 * 验证 JSON 数据及嵌套深度。
 */
function validateJsonValue(
    value: unknown,
    depth = 0,
): void {

    if (depth > 32) {

        invalid("内部请求 JSON 嵌套过深");
    }

    if (
        value === null ||
        typeof value === "string" ||
        typeof value === "boolean"
    ) {

        return;
    }

    if (typeof value === "number") {

        if (
            !Number.isFinite(value) ||
            (
                Number.isInteger(value) &&
                !Number.isSafeInteger(value)
            )
        ) {

            invalid("内部请求包含无效数字");
        }

        return;
    }

    if (Array.isArray(value)) {

        for (const item of value) {

            validateJsonValue(
                item,
                depth + 1,
            );
        }

        return;
    }

    if (isObject(value)) {

        for (
            const [key, item] of
            Object.entries(value)
        ) {

            if (
                key === "__proto__" ||
                key === "constructor" ||
                key === "prototype"
            ) {

                invalid("内部请求包含禁止使用的字段");
            }

            validateJsonValue(
                item,
                depth + 1,
            );
        }

        return;
    }

    invalid("内部请求包含非 JSON 数据");
}


function validatePayload(
    payload: unknown,
): asserts payload is Record<string, unknown> {

    if (!isObject(payload)) {

        invalid("内部请求 payload 必须为 JSON 对象");
    }

    validateJsonValue(payload);

    const serialized = JSON.stringify(payload);

    if (
        Buffer.byteLength(
            serialized,
            "utf8",
        ) > MAX_SIGNER_PAYLOAD_BYTES
    ) {

        invalid("内部请求 payload 超出大小限制");
    }
}


function validateIdentifier(
    value: unknown,
    name: string,
    maxLength: number,
): asserts value is string {

    if (
        typeof value !== "string" ||
        value.length > maxLength ||
        !/^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(
            value,
        )
    ) {

        invalid(`${name} 格式无效`);
    }
}


const ledgerOperations =
    new Set<string>(
        Object.values(LEDGER_OPERATIONS),
    );


/**
 * 验证账本查询参数。
 */
function validateLedgerPayload(
    operation: LedgerOperation,
    payload: Record<string, unknown>,
): void {

    switch (operation) {

        case LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW:

            assertExactKeys(payload, []);

            return;

        case LEDGER_OPERATIONS.GET_LEDGER_BLOCK:

            assertExactKeys(
                payload,
                ["block_number"],
            );

            if (
                typeof payload.block_number !== "string" ||
                !/^(0|[1-9][0-9]{0,19})$/.test(
                    payload.block_number,
                ) ||
                BigInt(payload.block_number) >
                    18446744073709551615n
            ) {

                invalid("区块编号无效");
            }

            return;

        case LEDGER_OPERATIONS.GET_LEDGER_TRANSACTION:

            assertExactKeys(
                payload,
                ["tx_id"],
            );

            if (
                typeof payload.tx_id !== "string" ||
                !/^[a-f0-9]{64}$/.test(
                    payload.tx_id,
                )
            ) {

                invalid("交易 ID 无效");
            }

            return;
    }
}


/**
 * 解析并验证内部签名请求。
 *
 * 此函数只验证通信协议，
 * 不负责认证、角色授权及对象级业务权限。
 */
export function parseSignerRequest(
    input: unknown,
): SignerRequest {

    if (!isObject(input)) {

        invalid("内部请求必须为 JSON 对象");
    }

    if (
        input.protocol_version !==
        SIGNER_PROTOCOL_VERSION
    ) {

        invalid("内部通信协议版本不受支持");
    }

    validateIdentifier(
        input.request_id,
        "request_id",
        128,
    );

    validateIdentifier(
        input.actor_id,
        "actor_id",
        64,
    );

    if (
        typeof input.operation !== "string"
    ) {

        invalid("内部请求 operation 无效");
    }

    validatePayload(input.payload);

    const commonKeys = [

        "protocol_version",

        "request_id",

        "actor_id",

        "kind",

        "operation",

        "payload",
    ];

    const base = {

        protocol_version: 1 as const,

        request_id: input.request_id,

        actor_id: input.actor_id,

        payload: input.payload,
    };

    switch (input.kind) {

        case "EVALUATE":

            assertExactKeys(
                input,
                commonKeys,
            );

            if (
                !isEvaluateOperation(
                    input.operation,
                )
            ) {

                invalid("不允许的内部查询操作");
            }

            if (
                input.operation ===
                EVALUATE_OPERATIONS.GET_CALLER_MSP
            ) {

                assertExactKeys(
                    input.payload,
                    [],
                );
            }

            return {

                ...base,

                kind: "EVALUATE",

                operation: input.operation,
            };

        case "SUBMIT":

            assertExactKeys(
                input,
                [
                    ...commonKeys,
                    "idempotency_key",
                ],
            );

            if (
                !isSubmitOperation(
                    input.operation,
                )
            ) {

                invalid("不允许的内部写操作");
            }

            validateIdentifier(

                input.idempotency_key,

                "idempotency_key",

                128,
            );

            return {

                ...base,

                kind: "SUBMIT",

                operation: input.operation,

                idempotency_key:
                    input.idempotency_key,
            };

        case "LEDGER": {

            assertExactKeys(
                input,
                commonKeys,
            );

            if (
                !ledgerOperations.has(
                    input.operation,
                )
            ) {

                invalid("不允许的内部账本操作");
            }

            const operation =
                input.operation as LedgerOperation;

            validateLedgerPayload(
                operation,
                input.payload,
            );

            return {

                ...base,

                kind: "LEDGER",

                operation,
            };
        }

        default:

            return invalid("内部请求 kind 无效");
    }
}


/**
 * 生成统一内部成功响应。
 */
export function signerSuccess(
    requestId: string,
    data: unknown,
): SignerSuccessResponse {

    return {

        protocol_version: 1,

        request_id: requestId,

        ok: true,

        data,
    };
}


/**
 * 生成统一内部失败响应。
 *
 * message 必须是经过安全适配的错误描述，
 * 不应传入 SDK 原始异常或私钥路径。
 */
export function signerFailure(
    requestId: string,
    code: string,
    message: string,
    txId: string | null = null,
): SignerFailureResponse {

    return {

        protocol_version: 1,

        request_id: requestId,

        ok: false,

        error: {

            code,

            message,

            tx_id: txId,
        },
    };
}