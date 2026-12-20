/**
 * 独立签名实例的交易跟踪存储。
 *
 * 每个实例使用独立目录。
 *
 * 特性：
 * - 请求作用域隔离
 * - 幂等请求摘要比较
 * - 原子文件替换
 * - 同进程并发写入串行化
 * - 最终交易状态保护
 * - 进程重启后的未完成交易恢复
 *
 * 不保存原始请求载荷、Token 或私钥。
 */

import {
    mkdir,
    open,
    readFile,
    readdir,
    rename,
    unlink,
} from "node:fs/promises";

import {
    join,
    resolve,
} from "node:path";

import {
    randomUUID,
} from "node:crypto";

import type {
    GatewayPrincipal,
} from "../auth/principal";

import {
    isSubmitOperation,
    type SubmitOperation,
} from "../fabric/contract";

import {
    TRANSACTION_STATUS,
    isFinalTransactionStatus,
    type TransactionStatus,
    type TransactionPhase,
} from "../types/transaction";

import {
    hashRequestScope,
    hashRequestPayload,
} from "./request-hash";


import {
    extractBusinessRefs,
    validateStoredBusinessRefs,
    primaryBusinessReference,
    type BusinessRefs,
} from "./business-refs";

export type TransactionStoreErrorCode =
    | "CONFLICT"
    | "INVALID_ARGUMENT"
    | "INVALID_STATE"
    | "NOT_FOUND"
    | "STORAGE_ERROR"
    | "CORRUPTED_RECORD";


export class TransactionStoreError extends Error {

    public readonly code:
        TransactionStoreErrorCode;

    public constructor(
        code: TransactionStoreErrorCode,
        message: string,
        cause?: unknown,
    ) {

        super(message, { cause });

        this.name = "TransactionStoreError";

        this.code = code;
    }
}


export interface StoredTransaction {

    readonly schema_version: 1;

    readonly record_id: string;

    readonly actor_id: string;

    readonly msp_id: string;

    readonly operation: SubmitOperation;

    readonly idempotency_key: string;

    readonly request_hash: string;

    readonly business_id: string | null;

    readonly business_refs?: BusinessRefs;

    readonly tx_id: string;

    readonly phase: TransactionPhase;

    readonly validation_status:
        TransactionStatus;

    readonly validation_code: number | null;

    readonly block_number: string | null;

    readonly created_at: string;

    readonly updated_at: string;
}


export interface ReserveTransactionInput {

    readonly operation: SubmitOperation;

    readonly idempotency_key: string;

    readonly payload:
        Readonly<Record<string, unknown>>;

    readonly tx_id: string;

    readonly business_id?: string | null;
}


export interface ReserveTransactionResult {

    readonly created: boolean;

    readonly record: StoredTransaction;
}


export interface TransactionUpdate {

    readonly phase: TransactionPhase;

    readonly validation_status:
        TransactionStatus;

    readonly validation_code: number | null;

    readonly block_number: string | null;
}


const PHASE_ORDER:
    Readonly<Record<TransactionPhase, number>> = {

        PROPOSAL: 0,

        ENDORSE: 1,

        SUBMIT: 2,

        COMMIT_STATUS: 3,
    };


const UINT64_MAX =
    18446744073709551615n;


function fail(
    code: TransactionStoreErrorCode,
    message: string,
): never {

    throw new TransactionStoreError(
        code,
        message,
    );
}


function isDigest(
    value: unknown,
): value is string {

    return (

        typeof value === "string" &&

        /^[a-f0-9]{64}$/.test(value)
    );
}


function isIdentifier(
    value: unknown,
    maxLength: number,
): value is string {

    return (

        typeof value === "string" &&

        value.length <= maxLength &&

        /^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(
            value,
        )
    );
}


function isBlockNumber(
    value: unknown,
): value is string {

    return (

        typeof value === "string" &&

        /^(0|[1-9][0-9]{0,19})$/.test(value) &&

        BigInt(value) <= UINT64_MAX
    );
}


function isTimestamp(
    value: unknown,
): value is string {

    if (typeof value !== "string") {

        return false;
    }

    const timestamp = Date.parse(value);

    return (

        Number.isFinite(timestamp) &&

        new Date(timestamp).toISOString() === value
    );
}


function isMissingFile(
    error: unknown,
): boolean {

    return (

        typeof error === "object" &&

        error !== null &&

        "code" in error &&

        error.code === "ENOENT"
    );
}


function validateState(
    state: TransactionUpdate,
): void {

    if (
        !Object.prototype.hasOwnProperty.call(
            PHASE_ORDER,
            state.phase,
        )
    ) {

        fail(
            "INVALID_ARGUMENT",
            "Invalid transaction phase",
        );
    }

    if (
        !Object.values(
            TRANSACTION_STATUS,
        ).includes(
            state.validation_status,
        )
    ) {

        fail(
            "INVALID_ARGUMENT",
            "Invalid transaction status",
        );
    }

    if (
        state.validation_code !== null &&
        (
            !Number.isInteger(
                state.validation_code,
            ) ||
            state.validation_code < 0 ||
            state.validation_code > 255
        )
    ) {

        fail(
            "INVALID_ARGUMENT",
            "Invalid validation code",
        );
    }

    if (
        state.block_number !== null &&
        !isBlockNumber(
            state.block_number,
        )
    ) {

        fail(
            "INVALID_ARGUMENT",
            "Invalid block number",
        );
    }

    if (
        isFinalTransactionStatus(
            state.validation_status,
        )
    ) {

        if (
            state.phase !== "COMMIT_STATUS" ||
            state.block_number === null ||
            state.validation_code === null
        ) {

            fail(
                "INVALID_STATE",
                "Final state requires commit evidence",
            );
        }

        if (
            state.validation_status === "VALID" &&
            state.validation_code !== 0
        ) {

            fail(
                "INVALID_STATE",
                "VALID requires validation code zero",
            );
        }

        if (
            state.validation_status === "INVALID" &&
            (
                state.validation_code === 0 ||
                state.validation_code === 254
            )
        ) {

            fail(
                "INVALID_STATE",
                "INVALID requires final failure code",
            );
        }

    } else {

        if (
            state.block_number !== null ||
            state.validation_code !== null
        ) {

            fail(
                "INVALID_STATE",
                "Unconfirmed state cannot contain final evidence",
            );
        }
    }
}


/**
 * 单个签名实例的交易存储。
 *
 * 同一目录只能由一个签名进程负责写入。
 */
export class TransactionStore {

    private readonly directory: string;

    private readonly principal:
        GatewayPrincipal;

    private queue: Promise<void> =
        Promise.resolve();


    public constructor(
        directory: string,
        principal: GatewayPrincipal,
    ) {

        if (
            typeof directory !== "string" ||
            directory.trim() === ""
        ) {

            fail(
                "INVALID_ARGUMENT",
                "Storage directory is required",
            );
        }

        this.directory =
            resolve(directory);

        this.principal =
            Object.freeze({
                ...principal,
            });
    }


    /**
     * 初始化存储目录。
     */
    public async initialize(): Promise<void> {

        try {

            await mkdir(
                this.directory,
                {
                    recursive: true,
                    mode: 0o700,
                },
            );

        } catch (error) {

            throw new TransactionStoreError(

                "STORAGE_ERROR",

                "Cannot initialize transaction storage",

                error,
            );
        }
    }


    /**
     * 同一实例中的修改操作串行执行。
     */
    private exclusive<T>(
        action: () => Promise<T>,
    ): Promise<T> {

        const result =
            this.queue.then(action);

        this.queue = result.then(

            () => undefined,

            () => undefined,
        );

        return result;
    }


    private recordId(
        operation: SubmitOperation,
        idempotencyKey: string,
    ): string {

        if (
            !isSubmitOperation(operation) ||
            !isIdentifier(
                idempotencyKey,
                128,
            )
        ) {

            return fail(
                "INVALID_ARGUMENT",
                "Invalid request scope",
            );
        }

        return hashRequestScope(

            this.principal.msp_id,

            this.principal.actor_id,

            operation,

            idempotencyKey,
        );
    }


    private recordPath(
        recordId: string,
    ): string {

        if (!isDigest(recordId)) {

            return fail(
                "INVALID_ARGUMENT",
                "Invalid record ID",
            );
        }

        return join(

            this.directory,

            `${recordId}.json`,
        );
    }


    /**
     * 检查磁盘记录的结构及身份归属。
     */
    private validateRecord(
        value: unknown,
        expectedId: string,
    ): StoredTransaction {

        if (
            typeof value !== "object" ||
            value === null ||
            Array.isArray(value)
        ) {

            return fail(
                "CORRUPTED_RECORD",
                "Invalid stored transaction",
            );
        }

        const record =
            value as StoredTransaction;

        if (
            record.schema_version !== 1 ||

            record.record_id !== expectedId ||

            record.actor_id !==
                this.principal.actor_id ||

            record.msp_id !==
                this.principal.msp_id ||

            !isSubmitOperation(
                record.operation,
            ) ||

            !isIdentifier(
                record.idempotency_key,
                128,
            ) ||

            !isDigest(
                record.request_hash,
            ) ||

            !isDigest(record.tx_id) ||

            (
                record.business_id !== null &&
                !isIdentifier(
                    record.business_id,
                    64,
                )
            ) ||

            !isTimestamp(record.created_at) ||

            !isTimestamp(record.updated_at) ||

            record.updated_at <
                record.created_at
        ) {

            return fail(
                "CORRUPTED_RECORD",
                "Stored transaction fields are invalid",
            );
        }

        const calculatedId =
            this.recordId(

                record.operation,

                record.idempotency_key,
            );

        if (calculatedId !== expectedId) {

            return fail(
                "CORRUPTED_RECORD",
                "Stored request scope mismatch",
            );
        }

        try {

            validateState(record);

        } catch (error) {

            throw new TransactionStoreError(

                "CORRUPTED_RECORD",

                "Stored transaction state is invalid",

                error,
            );
        }

        try {
            const refs = validateStoredBusinessRefs(
                record.operation,
                record.business_refs,
            );

            if (
                refs !== undefined &&
                primaryBusinessReference(
                    record.operation,
                    refs,
                ) !== record.business_id
            ) {
                throw new Error(
                    "Primary business reference mismatch",
                );
            }

            return Object.freeze({
                ...record,
                ...(refs === undefined
                    ? {}
                    : { business_refs: refs }),
            });

        } catch (error) {

            throw new TransactionStoreError(
                "CORRUPTED_RECORD",
                "Invalid stored business references",
                error,
            );
        }
    }


    private async readRecord(
        recordId: string,
    ): Promise<StoredTransaction | null> {

        let raw: string;

        try {

            raw = await readFile(

                this.recordPath(recordId),

                "utf8",
            );

        } catch (error) {

            if (isMissingFile(error)) {

                return null;
            }

            throw new TransactionStoreError(

                "STORAGE_ERROR",

                "Cannot read transaction record",

                error,
            );
        }

        try {

            return this.validateRecord(

                JSON.parse(raw),

                recordId,
            );

        } catch (error) {

            if (
                error instanceof
                    TransactionStoreError
            ) {

                throw error;
            }

            throw new TransactionStoreError(

                "CORRUPTED_RECORD",

                "Cannot decode transaction record",

                error,
            );
        }
    }


    /**
     * 先写临时文件并同步，再原子替换正式文件。
     */
    private async writeRecord(
        record: StoredTransaction,
    ): Promise<void> {

        const destination =
            this.recordPath(
                record.record_id,
            );

        const temporary =
            join(

                this.directory,

                `.${record.record_id}.${randomUUID()}.tmp`,
            );

        try {

            const handle =
                await open(
                    temporary,
                    "wx",
                    0o600,
                );

            try {

                await handle.writeFile(

                    JSON.stringify(record) + "\n",

                    "utf8",
                );

                await handle.sync();

            } finally {

                await handle.close();
            }

            await rename(
                temporary,
                destination,
            );

            // Linux 容器中同步目录元数据。
            // Windows 不支持同样的目录 fsync 方式。
            if (process.platform !== "win32") {

                const directoryHandle =
                    await open(
                        this.directory,
                        "r",
                    );

                try {

                    await directoryHandle.sync();

                } finally {

                    await directoryHandle.close();
                }
            }

        } catch (error) {

            await unlink(temporary).catch(
                () => undefined,
            );

            throw new TransactionStoreError(

                "STORAGE_ERROR",

                "Cannot persist transaction record",

                error,
            );
        }
    }


    /**
     * 根据业务请求作用域查询已有记录。
     */
    public async find(
        operation: SubmitOperation,
        idempotencyKey: string,
    ): Promise<StoredTransaction | null> {

        return this.readRecord(

            this.recordId(
                operation,
                idempotencyKey,
            ),
        );
    }


    /**
     * 检查同一幂等 Key 是否对应相同请求。
     */
    public async findMatchingRequest(
        operation: SubmitOperation,
        idempotencyKey: string,
        payload:
            Readonly<Record<string, unknown>>,
    ): Promise<StoredTransaction | null> {

        const record =
            await this.find(
                operation,
                idempotencyKey,
            );

        if (
            record &&
            record.request_hash !==
                hashRequestPayload(payload)
        ) {

            return fail(

                "CONFLICT",

                "Idempotency key already belongs to another request",
            );
        }

        return record;
    }


    /**
     * 保存新交易的 Proposal ID。
     *
     * created=false 表示已有请求，
     * 调用者必须停止提交新的 Proposal。
     */
    public async reserve(
        input: ReserveTransactionInput,
    ): Promise<ReserveTransactionResult> {

        return this.exclusive(async () => {

            const recordId =
                this.recordId(

                    input.operation,

                    input.idempotency_key,
                );

            if (!isDigest(input.tx_id)) {

                return fail(

                    "INVALID_ARGUMENT",

                    "Invalid Fabric transaction ID",
                );
            }

            const businessId =
                input.business_id ?? null;

            if (
                businessId !== null &&
                !isIdentifier(
                    businessId,
                    64,
                )
            ) {

                return fail(

                    "INVALID_ARGUMENT",

                    "Invalid business ID",
                );
            }

            let businessRefs: BusinessRefs;

            try {
                businessRefs = extractBusinessRefs(
                    input.operation,
                    input.payload,
                );

                if (
                    primaryBusinessReference(
                        input.operation,
                        businessRefs,
                    ) !== businessId
                ) {
                    throw new Error(
                        "Primary business reference mismatch",
                    );
                }

            } catch (error) {
                throw new TransactionStoreError(
                    "INVALID_ARGUMENT",
                    "Invalid business references",
                    error,
                );
            }

            const requestHash =
                hashRequestPayload(
                    input.payload,
                );

            const existing =
                await this.readRecord(
                    recordId,
                );

            if (existing) {

                if (
                    existing.request_hash !==
                        requestHash ||

                    existing.business_id !==
                        businessId
                ) {

                    return fail(

                        "CONFLICT",

                        "Idempotency key already belongs to another request",
                    );
                }

                return Object.freeze({

                    created: false,

                    record: existing,
                });
            }

            const now =
                new Date().toISOString();

            const record: StoredTransaction =
                Object.freeze({

                    schema_version: 1,

                    record_id: recordId,

                    actor_id:
                        this.principal.actor_id,

                    msp_id:
                        this.principal.msp_id,

                    operation:
                        input.operation,

                    idempotency_key:
                        input.idempotency_key,

                    request_hash:
                        requestHash,

                    business_id:
                        businessId,

                    business_refs:
                        businessRefs,

                    tx_id:
                        input.tx_id,

                    phase:
                        "PROPOSAL",

                    validation_status:
                        TRANSACTION_STATUS.PENDING,

                    validation_code:
                        null,

                    block_number:
                        null,

                    created_at:
                        now,

                    updated_at:
                        now,
                });

            await this.writeRecord(record);

            return Object.freeze({

                created: true,

                record,
            });
        });
    }


    /**
     * 更新交易阶段及验证状态。
     *
     * expectedTxId 用于防止其他 Proposal
     * 意外覆盖原始交易记录。
     */
    public async update(
        recordId: string,
        expectedTxId: string,
        update: TransactionUpdate,
    ): Promise<StoredTransaction> {

        return this.exclusive(async () => {

            validateState(update);

            const existing =
                await this.readRecord(
                    recordId,
                );

            if (!existing) {

                return fail(

                    "NOT_FOUND",

                    "Transaction record does not exist",
                );
            }

            if (
                existing.tx_id !==
                expectedTxId
            ) {

                return fail(

                    "CONFLICT",

                    "Transaction ID mismatch",
                );
            }

            if (
                PHASE_ORDER[update.phase] <
                PHASE_ORDER[existing.phase]
            ) {

                return fail(

                    "INVALID_STATE",

                    "Transaction phase cannot move backwards",
                );
            }

            if (
                isFinalTransactionStatus(
                    existing.validation_status,
                )
            ) {

                if (
                    existing.phase ===
                        update.phase &&

                    existing.validation_status ===
                        update.validation_status &&

                    existing.validation_code ===
                        update.validation_code &&

                    existing.block_number ===
                        update.block_number
                ) {

                    return existing;
                }

                return fail(

                    "INVALID_STATE",

                    "Final transaction state cannot be overwritten",
                );
            }

            if (
                existing.validation_status ===
                    TRANSACTION_STATUS.UNKNOWN &&

                update.validation_status ===
                    TRANSACTION_STATUS.PENDING
            ) {

                return fail(

                    "INVALID_STATE",

                    "UNKNOWN cannot return to PENDING",
                );
            }

            const now =
                new Date().toISOString();

            const record: StoredTransaction =
                Object.freeze({

                    ...existing,

                    phase:
                        update.phase,

                    validation_status:
                        update.validation_status,

                    validation_code:
                        update.validation_code,

                    block_number:
                        update.block_number,

                    updated_at:
                        now < existing.updated_at
                            ? existing.updated_at
                            : now,
                });

            await this.writeRecord(record);

            return record;
        });
    }


    /**
     * 读取当前实例的全部交易记录。
     *
     * 遇到损坏记录时明确报错，
     * 不静默忽略或删除。
     */
    public async list():
        Promise<readonly StoredTransaction[]> {

        return this.exclusive(async () => {

            let names: string[];

            try {

                names = await readdir(
                    this.directory,
                );

            } catch (error) {

                throw new TransactionStoreError(

                    "STORAGE_ERROR",

                    "Cannot list transaction records",

                    error,
                );
            }

            const records:
                StoredTransaction[] = [];

            for (const name of names.sort()) {

                if (
                    !/^[a-f0-9]{64}\.json$/.test(
                        name,
                    )
                ) {

                    continue;
                }

                const record =
                    await this.readRecord(
                        name.slice(0, -5),
                    );

                if (!record) {

                    return fail(

                        "STORAGE_ERROR",

                        "Transaction record disappeared",
                    );
                }

                records.push(record);
            }

            return Object.freeze(records);
        });
    }


    /**
     * 查询未获得最终验证状态的交易。
     *
     * 用于进程重启后的账本恢复。
     */
    public async listUnresolved():
        Promise<readonly StoredTransaction[]> {

        const records =
            await this.list();

        return Object.freeze(

            records.filter(

                record =>
                    !isFinalTransactionStatus(
                        record.validation_status,
                    ),
            ),
        );
    }


    /**
     * 根据 Fabric tx_id 查询本地跟踪记录。
     */
    public async findByTransactionId(
        txId: string,
    ): Promise<StoredTransaction | null> {

        if (!isDigest(txId)) {

            return fail(

                "INVALID_ARGUMENT",

                "Invalid Fabric transaction ID",
            );
        }

        const records =
            await this.list();

        const matches =
            records.filter(

                record =>
                    record.tx_id === txId,
            );

        if (matches.length > 1) {

            return fail(

                "CORRUPTED_RECORD",

                "Duplicate transaction tracking records",
            );
        }

        return matches[0] ?? null;
    }
}