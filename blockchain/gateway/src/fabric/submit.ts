/**
 * Fabric 写操作提交模块。
 *
 * 显式拆分 Proposal、Endorse、Submit、
 * Commit Status 四个阶段。
 *
 * 不在网络异常时自动重新创建交易。
 */

import type {
    FabricConnection,
} from "./connection";

import {
    isSubmitOperation,
    type SubmitOperation,
} from "./contract";

import type {
    TransactionPhase,
    TransactionState,
} from "../types/transaction";

import {
    confirmCommit,
    pendingTransaction,
    unknownTransaction,
    type CommitConfirmation,
} from "./commit-status";


export type FabricSubmitErrorCode =
    | "OPERATION_NOT_ALLOWED"
    | "INVALID_ARGUMENT"
    | "PROPOSAL_FAILED"
    | "ENDORSE_FAILED"
    | "TRACKING_FAILED";


/**
 * 交易提交前的异常。
 *
 * 这些异常不应被解释为链上 INVALID。
 */
export class FabricSubmitError extends Error {

    public readonly code: FabricSubmitErrorCode;

    public readonly operation: string;

    public readonly phase: TransactionPhase;

    public readonly tx_id: string | null;

    public constructor(
        code: FabricSubmitErrorCode,
        operation: string,
        phase: TransactionPhase,
        txId: string | null,
        message: string,
        cause?: unknown,
    ) {

        super(message, { cause });

        this.name = "FabricSubmitError";

        this.code = code;

        this.operation = operation;

        this.phase = phase;

        this.tx_id = txId;
    }
}


/**
 * 写操作请求。
 *
 * 按照当前 06 接口约定：
 * payload_json + idempotency_key。
 */
export interface FabricSubmitRequest {

    readonly operation: SubmitOperation;

    readonly payload: Readonly<
        Record<string, unknown>
    >;

    readonly idempotency_key: string;
}


/**
 * 交易提交前必须记录的信息。
 *
 * 在真正调用 Submit 前保存，
 * 防止进程退出或网络异常导致交易 ID 丢失。
 */
export interface SubmissionCheckpoint {

    readonly tx_id: string;

    readonly operation: SubmitOperation;

    readonly actor_id: string;

    readonly msp_id: string;

    readonly idempotency_key: string;

    readonly phase: "SUBMIT";

    readonly created_at: string;
}


/**
 * 提交前持久化回调。
 *
 * 必须成功完成后才能发送交易。
 * 后续由交易跟踪存储模块实现。
 */
export type BeforeSubmitHook = (
    checkpoint: SubmissionCheckpoint,
) => Promise<void>;


/**
 * 已发送或可能已发送的交易。
 *
 * endorsement_result 是背书阶段的原始返回值，
 * 不代表交易已经通过账本验证。
 */
export interface FabricSubmission {

    readonly operation: SubmitOperation;

    readonly tx_id: string;

    readonly state: TransactionState;

    readonly endorsement_result: Uint8Array;

    readonly submission_acknowledged: boolean;

    waitForCommit(): Promise<CommitConfirmation>;
}


/**
 * 验证并序列化写操作参数。
 */
function serializePayload(
    request: FabricSubmitRequest,
): string {

    try {

        if (
            typeof request.payload !== "object" ||
            request.payload === null ||
            Array.isArray(request.payload)
        ) {

            throw new Error(
                "Payload must be an object",
            );
        }

        const serialized = JSON.stringify(

            request.payload,

            (_key, value: unknown) => {

                if (
                    value === undefined ||
                    typeof value === "function" ||
                    typeof value === "symbol" ||
                    typeof value === "bigint"
                ) {

                    throw new Error(
                        "Unsupported JSON value",
                    );
                }

                if (
                    typeof value === "number" &&
                    (
                        !Number.isFinite(value) ||
                        (
                            Number.isInteger(value) &&
                            !Number.isSafeInteger(value)
                        )
                    )
                ) {

                    throw new Error(
                        "Invalid JSON number",
                    );
                }

                return value;
            },
        );

        if (
            typeof serialized !== "string" ||
            Buffer.byteLength(
                serialized,
                "utf8",
            ) > 256 * 1024
        ) {

            throw new Error(
                "Invalid payload size",
            );
        }

        const parsed: unknown =
            JSON.parse(serialized);

        if (
            typeof parsed !== "object" ||
            parsed === null ||
            Array.isArray(parsed)
        ) {

            throw new Error(
                "Serialized payload must be an object",
            );
        }

        return serialized;

    } catch (error) {

        throw new FabricSubmitError(

            "INVALID_ARGUMENT",

            request.operation,

            "PROPOSAL",

            null,

            "链码写操作参数无效",

            error,
        );
    }
}


/**
 * 校验幂等键。
 *
 * 暂时使用 ASCII 标识符，
 * 长度限制为 128 个字符。
 */
function validateIdempotencyKey(
    request: FabricSubmitRequest,
): void {

    if (
        typeof request.idempotency_key !== "string" ||
        !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/.test(
            request.idempotency_key,
        )
    ) {

        throw new FabricSubmitError(

            "INVALID_ARGUMENT",

            request.operation,

            "PROPOSAL",

            null,

            "幂等键格式无效",
        );
    }
}


/**
 * 创建、背书并提交 Fabric 交易。
 *
 * 返回 PENDING：
 * 排序服务已确认接收，但尚未确认账本验证结果。
 *
 * 返回 UNKNOWN：
 * Submit 阶段出现异常，无法判断交易是否已经发送。
 *
 * Proposal 或 Endorse 阶段失败：
 * 抛出异常，不执行 Submit。
 */
export async function submitFabricTransaction(
    connection: FabricConnection,
    request: FabricSubmitRequest,
    beforeSubmit: BeforeSubmitHook,
): Promise<FabricSubmission> {

    const operation = request.operation;

    if (!isSubmitOperation(operation)) {

        throw new FabricSubmitError(

            "OPERATION_NOT_ALLOWED",

            operation,

            "PROPOSAL",

            null,

            "不允许执行该链码写操作",
        );
    }

    if (typeof beforeSubmit !== "function") {

        throw new FabricSubmitError(

            "TRACKING_FAILED",

            operation,

            "PROPOSAL",

            null,

            "缺少交易提交前跟踪回调",
        );
    }

    validateIdempotencyKey(request);

    const payloadJson =
        serializePayload(request);


    // Phase 1: Proposal

    let proposal;

    let txId: string;

    try {

        const contract =
            connection.getContract();

        proposal = contract.newProposal(

            operation,

            {
                arguments: [

                    payloadJson,

                    request.idempotency_key,
                ],
            },
        );

        txId = proposal.getTransactionId();

        if (
            typeof txId !== "string" ||
            !/^[a-f0-9]{64}$/.test(txId)
        ) {

            throw new Error(
                "Invalid Fabric transaction ID",
            );
        }

    } catch (error) {

        throw new FabricSubmitError(

            "PROPOSAL_FAILED",

            operation,

            "PROPOSAL",

            null,

            "无法创建 Fabric 交易提案",

            error,
        );
    }


    // Phase 2: Endorse

    let transaction;

    let endorsementResult: Uint8Array;

    try {

        transaction = await proposal.endorse();

        if (
            transaction.getTransactionId() !== txId
        ) {

            throw new Error(
                "Endorsed transaction ID mismatch",
            );
        }

        endorsementResult = Uint8Array.from(
            transaction.getResult(),
        );

    } catch (error) {

        throw new FabricSubmitError(

            "ENDORSE_FAILED",

            operation,

            "ENDORSE",

            txId,

            "Fabric 交易背书失败",

            error,
        );
    }


    // Phase 3: Persist submission checkpoint

    try {

        await beforeSubmit(

            Object.freeze({

                tx_id: txId,

                operation,

                actor_id:
                    connection.info.principal.actor_id,

                msp_id:
                    connection.info.principal.msp_id,

                idempotency_key:
                    request.idempotency_key,

                phase: "SUBMIT",

                created_at:
                    new Date().toISOString(),
            }),
        );

    } catch (error) {

        throw new FabricSubmitError(

            "TRACKING_FAILED",

            operation,

            "SUBMIT",

            txId,

            "交易跟踪记录保存失败，未发送交易",

            error,
        );
    }


    // Phase 4: Submit

    try {

        const submitted =
            await transaction.submit();

        if (
            submitted.getTransactionId() !== txId
        ) {

            throw new Error(
                "Submitted transaction ID mismatch",
            );
        }

        let confirmation:
            Promise<CommitConfirmation> | undefined;

        return Object.freeze({

            operation,

            tx_id: txId,

            state: pendingTransaction(txId),

            endorsement_result:
                endorsementResult,

            submission_acknowledged: true,

            waitForCommit():

                Promise<CommitConfirmation> {

                confirmation ??=
                    confirmCommit(submitted);

                return confirmation;
            },
        });

    } catch (error) {

        // Submit 已经开始。
        // 即使 SDK 抛出异常，也不能断言交易未上链。

        const unknown =
            unknownTransaction(txId, error);

        return Object.freeze({

            operation,

            tx_id: txId,

            state: unknown,

            endorsement_result:
                endorsementResult,

            submission_acknowledged: false,

            async waitForCommit():

                Promise<CommitConfirmation> {

                return unknown;
            },
        });
    }
}