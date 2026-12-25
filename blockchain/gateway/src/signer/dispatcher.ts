/**
 * 独立签名实例的操作分发器。
 *
 * 负责固定身份检查、角色授权、Fabric 操作执行、
 * 幂等请求处理及交易状态持久化。
 */

import {
    matchesFabricPrincipal,
    type GatewayPrincipal,
} from "../auth/principal";

import {
    assertOperationAllowed,
    PermissionDeniedError,
    LEDGER_OPERATIONS,
} from "../auth/permissions";

import type {
    FabricConnection,
} from "../fabric/connection";

import {
    EVALUATE_OPERATIONS,
} from "../fabric/contract";

import {
    evaluateJson,
    getCallerMsp,
} from "../fabric/evaluate";

import {
    submitFabricTransaction,
    FabricSubmitError,
} from "../fabric/submit";

import {
    getLedgerOverview,
    getLedgerBlock,
    getLedgerTransaction,
} from "../fabric/ledger-query";

import {
    recoverTransactionStatus,
} from "../fabric/transaction-status";

import {
    TransactionStore,
    TransactionStoreError,
    type StoredTransaction,
} from "../storage/transaction-store";

import {
    isFinalTransactionStatus,
} from "../types/transaction";

import type {
    SignerRequest,
    SignerSubmitRequest,
    SignerSubmissionResult,
} from "./protocol";


/**
 * 提交前发现其他并发请求已经保留交易。
 *
 * 必须阻止当前 Proposal 继续提交。
 */
class ExistingTransactionError extends Error {

    public constructor() {

        super("Transaction already reserved");

        this.name = "ExistingTransactionError";
    }
}


import {
    recoverSignerReceipt,
} from "./receipt-recovery";

export class SignerDispatcher {

    private readonly active =
        new Map<string, Promise<void>>();

    public constructor(

        private readonly principal:
            GatewayPrincipal,

        private readonly connection:
            FabricConnection,

        private readonly store:
            TransactionStore,
    ) {

        if (
            !matchesFabricPrincipal(
                principal,
                connection.info.principal,
            )
        ) {

            throw new Error(
                "Signer connection identity mismatch",
            );
        }
    }


    /**
     * 所有内部请求均需经过固定身份和角色检查。
     */
    public async dispatch(
        request: SignerRequest,
    ): Promise<unknown> {

        if (
            request.actor_id !==
            this.principal.actor_id
        ) {

            throw new PermissionDeniedError(
                request.operation,
            );
        }

        assertOperationAllowed(

            this.principal,

            request.operation,
        );

        switch (request.kind) {

            case "EVALUATE":

                if (
                    request.operation ===
                    EVALUATE_OPERATIONS.GET_CALLER_MSP
                ) {

                    return {

                        msp_id:
                            await getCallerMsp(
                                this.connection,
                            ),
                    };
                }

                return evaluateJson(

                    this.connection,

                    request.operation,

                    request.payload,
                );

            case "SUBMIT":

                return this.submit(request);

            case "LEDGER":

                switch (request.operation) {

                    case LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW:

                        return getLedgerOverview(
                            this.connection,
                        );

                    case LEDGER_OPERATIONS.GET_LEDGER_BLOCK:

                        return getLedgerBlock(

                            this.connection,

                            request.payload.block_number as string,
                        );

                    case LEDGER_OPERATIONS.GET_LEDGER_TRANSACTION:

                        return this.queryTransaction(

                            request.payload.tx_id as string,
                        );
                }
        }
    }


    /**
     * 生成内部交易结果。
     *
     * 当前不将背书结果作为业务回执返回。
     * 后续通过正式链码回执恢复业务结果。
     */
    private toResult(
        record: StoredTransaction,
    ): SignerSubmissionResult {

        return {

            tx_id:
                record.tx_id,

            validation_status:
                record.validation_status,

            validation_code:
                record.validation_code,

            block_number:
                record.block_number,

            business_id:
                record.business_id,

            ...(record.business_refs === undefined
                ? {}
                : {
                    business_refs:
                        record.business_refs,
                }),

            result:
                null,
        };
    }


    /**
     * 从已确认的请求参数提取业务对象 ID。
     *
     * 这里只用于本地跟踪，不作为链上业务证明。
     */
    private async toRecoveredResult(
        record: StoredTransaction,
    ): Promise<SignerSubmissionResult> {

        const result = this.toResult(record);

        const originalReceipt = await recoverSignerReceipt(
            this.principal,
            this.connection,
            record,
        );

        return {
            ...result,
            original_receipt: originalReceipt,
        };
    }


    private businessId(
        request: SignerSubmitRequest,
    ): string | null {

        let field: string;

        switch (request.operation) {

            case "RegisterAgent":
            case "UpdateAgentPrice":
            case "RetireAgent":

                field = "agent_id";

                break;

            case "CreateOrderAndEscrow":
            case "SubmitEvidence":
            case "RecordFailure":

                field = "order_id";

                break;

            case "StartReview":
            case "SubmitVote":

                field = "review_id";

                break;
        }

        const value =
            request.payload[field];

        if (
            typeof value !== "string" ||
            !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(
                value,
            )
        ) {

            throw new TransactionStoreError(

                "INVALID_ARGUMENT",

                "Missing or invalid business ID",
            );
        }

        return value;
    }


    /**
     * 恢复已有交易状态。
     *
     * 正在执行的交易不重复发起恢复查询，
     * 避免覆盖正在推进的交易状态。
     */
    private async recover(
        record: StoredTransaction,
    ): Promise<StoredTransaction> {

        if (
            isFinalTransactionStatus(
                record.validation_status,
            ) ||
            this.active.has(record.record_id)
        ) {

            return record;
        }

        const recovered =
            await recoverTransactionStatus(

                this.connection,

                record.tx_id,
            );

        const latest =
            await this.store.find(

                record.operation,

                record.idempotency_key,
            );

        if (!latest) {

            throw new TransactionStoreError(

                "NOT_FOUND",

                "Transaction record disappeared",
            );
        }

        if (
            isFinalTransactionStatus(
                latest.validation_status,
            ) ||
            this.active.has(latest.record_id)
        ) {

            return latest;
        }

        try {

            return await this.store.update(

                latest.record_id,

                latest.tx_id,

                {

                    phase:
                        "COMMIT_STATUS",

                    validation_status:
                        recovered.validation_status,

                    validation_code:
                        isFinalTransactionStatus(
                            recovered.validation_status,
                        )
                            ? recovered.validation_code
                            : null,

                    block_number:
                        isFinalTransactionStatus(
                            recovered.validation_status,
                        )
                            ? recovered.block_number
                            : null,
                },
            );

        } catch (error) {

            // 其他恢复任务可能已经保存最终状态。
            const current =
                await this.store.find(

                    latest.operation,

                    latest.idempotency_key,
                );

            if (
                current &&
                isFinalTransactionStatus(
                    current.validation_status,
                )
            ) {

                return current;
            }

            throw error;
        }
    }


    /**
     * 查询账本交易及本实例的跟踪记录。
     */
    private async queryTransaction(
        txId: string,
    ): Promise<unknown> {

        const record =
            await this.store.findByTransactionId(
                txId,
            );

        if (!record) {

            const recovered =
                await recoverTransactionStatus(

                    this.connection,

                    txId,
                );

            if (
                !isFinalTransactionStatus(
                    recovered.validation_status,
                )
            ) {

                return {

                    tx_id: txId,

                    validation_status: "UNKNOWN",

                    block_number: null,

                    validation_code: null,

                    business_id: null,

                    tx_type: null,
                };
            }

            return getLedgerTransaction(

                this.connection,

                txId,
            );
        }

        const current =
            await this.recover(record);

        return {

            ...await this.toRecoveredResult(current),

            business_id:
                current.business_id,

            tx_type:
                current.operation,
        };
    }


    /**
     * 处理业务写请求。
     */
    private async submit(
        request: SignerSubmitRequest,
    ): Promise<SignerSubmissionResult> {

        const businessId =
            this.businessId(request);

        const existing =
            await this.store.findMatchingRequest(

                request.operation,

                request.idempotency_key,

                request.payload,
            );

        if (existing) {

            return this.toRecoveredResult(

                await this.recover(existing),
            );
        }

        let reserved:
            StoredTransaction | undefined;

        let releaseActive:
            (() => void) | undefined;

        try {

            const submission =
                await submitFabricTransaction(

                    this.connection,

                    request,

                    async checkpoint => {

                        const reservation =
                            await this.store.reserve({

                                operation:
                                    request.operation,

                                idempotency_key:
                                    request.idempotency_key,

                                payload:
                                    request.payload,

                                tx_id:
                                    checkpoint.tx_id,

                                business_id:
                                    businessId,
                            });

                        if (!reservation.created) {

                            throw new ExistingTransactionError();
                        }

                        reserved =
                            reservation.record;

                        const active =
                            new Promise<void>(
                                resolve => {

                                    releaseActive =
                                        resolve;
                                },
                            );

                        this.active.set(

                            reserved.record_id,

                            active,
                        );

                        // 只有 SUBMIT 阶段已经持久化，
                        // 才允许实际发送交易。
                        reserved =
                            await this.store.update(

                                reserved.record_id,

                                reserved.tx_id,

                                {

                                    phase: "SUBMIT",

                                    validation_status:
                                        "PENDING",

                                    validation_code:
                                        null,

                                    block_number:
                                        null,
                                },
                            );
                    },
                );

            if (!reserved) {

                throw new Error(
                    "Missing transaction checkpoint",
                );
            }

            const record = reserved;

            if (
                !submission.submission_acknowledged
            ) {

                const updated =
                    await this.store.update(

                        record.record_id,

                        record.tx_id,

                        {

                            phase: "SUBMIT",

                            validation_status:
                                "UNKNOWN",

                            validation_code:
                                null,

                            block_number:
                                null,
                        },
                    );

                return this.toResult(updated);
            }

            // 后台等待最终确认。
            // 不阻塞内部 HTTP 请求直到 Commit Status 返回。
            const completion = async () => {

                try {

                    const confirmed =
                        await submission.waitForCommit();

                    await this.store.update(

                        record.record_id,

                        record.tx_id,

                        {

                            phase: "COMMIT_STATUS",

                            validation_status:
                                confirmed.validation_status,

                            validation_code:
                                confirmed.validation_code,

                            block_number:
                                confirmed.block_number,
                        },
                    );

                } catch {

                    // 保留提交前已持久化的记录。
                    // 后续使用真实账本恢复。
                    console.error(
                        "Transaction confirmation persistence failed",
                    );

                } finally {

                    this.active.delete(
                        record.record_id,
                    );

                    releaseActive?.();
                }
            };

            void completion();

            // 将活动记录的清理责任交给后台确认任务。
            reserved = undefined;

            return this.toResult(record);

        } catch (error) {

            if (
                error instanceof FabricSubmitError &&
                error.cause instanceof ExistingTransactionError
            ) {

                const original =
                    await this.store.findMatchingRequest(

                        request.operation,

                        request.idempotency_key,

                        request.payload,
                    );

                if (original) {

                    return this.toRecoveredResult(

                        await this.recover(original),
                    );
                }
            }

            // 保留幂等冲突的原始错误分类。
            if (
                error instanceof FabricSubmitError &&
                error.cause instanceof TransactionStoreError
            ) {

                throw error.cause;
            }

            throw error;

        } finally {

            if (reserved) {

                this.active.delete(
                    reserved.record_id,
                );

                releaseActive?.();
            }
        }
    }


    /**
     * 进程关闭前等待后台确认任务结束。
     */
    public async drain(): Promise<void> {

        await Promise.allSettled(

            [...this.active.values()],
        );
    }
}