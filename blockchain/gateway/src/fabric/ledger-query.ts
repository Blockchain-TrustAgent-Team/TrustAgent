/**
 * Fabric 账本只读查询模块。
 *
 * 通过 QSCC 系统链码查询真实账本，
 * 不依赖 TrustAgent 业务链码。
 *
 * 不对外返回完整交易载荷、签名证书、
 * 背书内容或读写集。
 */

import {
    common,
    peer,
} from "@hyperledger/fabric-protos";

import type {
    FabricConnection,
} from "./connection";

import {
    TRANSACTION_STATUS,
    type TransactionStatus,
} from "../types/transaction";


const UINT64_MAX = 18446744073709551615n;

const TRANSACTIONS_FILTER_INDEX = 2;


/**
 * 账本查询错误分类。
 */
export type LedgerQueryErrorCode =
    | "INVALID_ARGUMENT"
    | "QUERY_FAILED"
    | "INVALID_RESPONSE";


export class LedgerQueryError extends Error {

    public readonly code: LedgerQueryErrorCode;

    public readonly operation: string;

    public constructor(
        code: LedgerQueryErrorCode,
        operation: string,
        message: string,
        cause?: unknown,
    ) {

        super(message, { cause });

        this.name = "LedgerQueryError";

        this.code = code;

        this.operation = operation;
    }
}


/**
 * 当前连接 Peer 的账本概况。
 *
 * height 表示区块总数，
 * 最新区块编号为 height - 1。
 */
export interface LedgerOverview {

    readonly channel: string;

    readonly height: string;

    readonly latest_block_number: string | null;

    readonly current_block_hash: string;

    readonly previous_block_hash: string;
}


/**
 * 区块中的交易摘要。
 */
export interface LedgerBlockTransaction {

    readonly tx_id: string;

    readonly tx_type: string;

    readonly validation_code: number | null;

    readonly validation_status: TransactionStatus;
}


/**
 * 区块摘要。
 */
export interface LedgerBlock {

    readonly channel: string;

    readonly block_number: string;

    readonly previous_hash: string;

    readonly data_hash: string;

    readonly transaction_count: number;

    readonly transactions:
        readonly LedgerBlockTransaction[];
}


/**
 * 根据交易 ID 查询的账本交易摘要。
 */
export interface LedgerTransaction {

    readonly tx_id: string;

    readonly channel: string;

    readonly block_number: string;

    readonly tx_type: string;

    readonly validation_code: number | null;

    readonly validation_status: TransactionStatus;
}


/**
 * 校验并转换 uint64。
 *
 * 不接受已经发生精度丢失的 JavaScript number。
 */
function parseUint64(
    value: string | number | bigint,
    operation: string,
): bigint {

    if (
        typeof value === "number" &&
        !Number.isSafeInteger(value)
    ) {

        throw new LedgerQueryError(

            "INVALID_RESPONSE",

            operation,

            "账本数值超出 JavaScript 安全整数范围",
        );
    }

    const text = String(value);

    if (!/^(0|[1-9][0-9]*)$/.test(text)) {

        throw new LedgerQueryError(

            "INVALID_RESPONSE",

            operation,

            "账本 uint64 格式无效",
        );
    }

    const result = BigInt(text);

    if (result > UINT64_MAX) {

        throw new LedgerQueryError(

            "INVALID_RESPONSE",

            operation,

            "账本数值超出 uint64 范围",
        );
    }

    return result;
}


/**
 * 校验外部传入的区块编号。
 */
function validateBlockNumber(
    value: string,
): string {

    if (
        typeof value !== "string" ||
        !/^(0|[1-9][0-9]{0,19})$/.test(value) ||
        BigInt(value) > UINT64_MAX
    ) {

        throw new LedgerQueryError(

            "INVALID_ARGUMENT",

            "GetBlockByNumber",

            "区块编号格式无效",
        );
    }

    return value;
}


/**
 * 校验 Fabric 交易 ID。
 */
export function validateTransactionId(
    txId: string,
): void {

    if (
        typeof txId !== "string" ||
        !/^[a-f0-9]{64}$/.test(txId)
    ) {

        throw new LedgerQueryError(

            "INVALID_ARGUMENT",

            "GetTransactionByID",

            "Fabric 交易 ID 格式无效",
        );
    }
}


/**
 * 转换 Fabric 原始交易验证代码。
 *
 * 只有已识别的最终验证代码才转换为 INVALID。
 * 未知代码或 NOT_VALIDATED 返回 UNKNOWN。
 */
export function mapLedgerValidationCode(
    code: number | null,
): TransactionStatus {

    if (code === 0) {

        return TRANSACTION_STATUS.VALID;
    }

    if (
        code !== null &&
        Number.isInteger(code) &&
        code !== 254 &&
        Object.values(peer.TxValidationCode).some(
            (value) => value === code,
        )
    ) {

        return TRANSACTION_STATUS.INVALID;
    }

    return TRANSACTION_STATUS.UNKNOWN;
}


/**
 * 将账本字节转换为小写十六进制。
 */
function toHex(
    bytes: Uint8Array,
): string {

    return Buffer.from(bytes).toString("hex");
}


/**
 * 调用 QSCC 系统链码。
 *
 * 操作名称由内部方法固定，
 * 不接受 HTTP 用户指定任意系统链码操作。
 */
async function evaluateQscc(
    connection: FabricConnection,
    operation: string,
    args: readonly string[] = [],
): Promise<Uint8Array> {

    try {

        const qscc = connection
            .getNetwork()
            .getContract("qscc");

        return await qscc.evaluateTransaction(

            operation,

            connection.info.channel_name,

            ...args,
        );

    } catch (error) {

        throw new LedgerQueryError(

            "QUERY_FAILED",

            operation,

            "Fabric 账本查询失败",

            error,
        );
    }
}


/**
 * 统一处理 Protobuf 解码错误。
 */
function decodeResponse<T>(
    operation: string,
    decoder: () => T,
): T {

    try {

        return decoder();

    } catch (error) {

        if (error instanceof LedgerQueryError) {

            throw error;
        }

        throw new LedgerQueryError(

            "INVALID_RESPONSE",

            operation,

            "无法解析 Fabric 账本响应",

            error,
        );
    }
}


/**
 * 从交易 Envelope 中提取 ChannelHeader。
 *
 * 不读取交易参数、证书、签名和读写集。
 */
function decodeChannelHeader(
    envelope: common.Envelope,
): common.ChannelHeader {

    const payload = common.Payload.deserializeBinary(
        envelope.getPayload_asU8(),
    );

    const header = payload.getHeader();

    if (!header) {

        throw new Error(
            "Missing transaction header",
        );
    }

    const channelHeader =
        common.ChannelHeader.deserializeBinary(

            header.getChannelHeader_asU8(),
        );

    if (!channelHeader.getChannelId()) {

        throw new Error(
            "Missing transaction channel",
        );
    }

    return channelHeader;
}


/**
 * 将 Fabric HeaderType 转换为可读名称。
 */
function transactionTypeName(
    type: number,
): string {

    const name = Object.entries(common.HeaderType).find(
        ([, value]) => value === type,
    )?.[0];

    return typeof name === "string"
        ? name
        : `UNKNOWN_${type}`;
}


/**
 * 查询当前 Peer 的区块链概况。
 */
export async function getLedgerOverview(
    connection: FabricConnection,
): Promise<LedgerOverview> {

    const operation = "GetChainInfo";

    const raw = await evaluateQscc(

        connection,

        operation,
    );

    return decodeResponse(operation, () => {

        const info =
            common.BlockchainInfo.deserializeBinary(
                raw,
            );

        const height = parseUint64(

            info.getHeight(),

            operation,
        );

        return Object.freeze({

            channel:
                connection.info.channel_name,

            height:
                height.toString(10),

            latest_block_number:
                height === 0n
                    ? null
                    : (height - 1n).toString(10),

            current_block_hash:
                toHex(
                    info.getCurrentblockhash_asU8(),
                ),

            previous_block_hash:
                toHex(
                    info.getPreviousblockhash_asU8(),
                ),
        });
    });
}


/**
 * 解析区块及其中的交易验证结果。
 */
function decodeBlock(
    raw: Uint8Array,
    expectedChannel: string,
    operation: string,
): LedgerBlock {

    return decodeResponse(operation, () => {

        const block =
            common.Block.deserializeBinary(raw);

        const header = block.getHeader();

        const data = block.getData();

        const metadata = block.getMetadata();

        if (!header || !data || !metadata) {

            throw new Error(
                "Incomplete Fabric block",
            );
        }

        const blockNumber = parseUint64(

            header.getNumber(),

            operation,
        );

        const envelopes =
            data.getDataList_asU8();

        const metadataEntries =
            metadata.getMetadataList_asU8();

        const validationFilter =
            metadataEntries[
                TRANSACTIONS_FILTER_INDEX
            ];

        const transactions:
            LedgerBlockTransaction[] = [];

        for (
            let index = 0;
            index < envelopes.length;
            index++
        ) {

            const envelope =
                common.Envelope.deserializeBinary(
                    envelopes[index],
                );

            const channelHeader =
                decodeChannelHeader(envelope);

            if (
                channelHeader.getChannelId() !==
                expectedChannel
            ) {

                throw new Error(
                    "Block channel mismatch",
                );
            }

            const validationCode =
                validationFilter &&
                index < validationFilter.length

                    ? validationFilter[index]

                    : null;

            transactions.push(

                Object.freeze({

                    tx_id:
                        channelHeader.getTxId(),

                    tx_type:
                        transactionTypeName(
                            channelHeader.getType(),
                        ),

                    validation_code:
                        validationCode,

                    validation_status:
                        mapLedgerValidationCode(
                            validationCode,
                        ),
                }),
            );
        }

        return Object.freeze({

            channel:
                expectedChannel,

            block_number:
                blockNumber.toString(10),

            previous_hash:
                toHex(
                    header.getPreviousHash_asU8(),
                ),

            data_hash:
                toHex(
                    header.getDataHash_asU8(),
                ),

            transaction_count:
                transactions.length,

            transactions:
                Object.freeze(transactions),
        });
    });
}


/**
 * 根据区块编号查询真实区块。
 */
export async function getLedgerBlock(
    connection: FabricConnection,
    blockNumber: string,
): Promise<LedgerBlock> {

    const operation = "GetBlockByNumber";

    const number =
        validateBlockNumber(blockNumber);

    const raw = await evaluateQscc(

        connection,

        operation,

        [number],
    );

    const block = decodeBlock(

        raw,

        connection.info.channel_name,

        operation,
    );

    if (block.block_number !== number) {

        throw new LedgerQueryError(

            "INVALID_RESPONSE",

            operation,

            "返回区块编号与查询条件不一致",
        );
    }

    return block;
}


/**
 * 根据交易 ID 查询交易所在区块。
 */
async function getBlockByTransactionId(
    connection: FabricConnection,
    txId: string,
): Promise<LedgerBlock> {

    validateTransactionId(txId);

    const operation = "GetBlockByTxID";

    const raw = await evaluateQscc(

        connection,

        operation,

        [txId],
    );

    return decodeBlock(

        raw,

        connection.info.channel_name,

        operation,
    );
}


/**
 * 查询已经进入账本的交易。
 *
 * 使用 GetTransactionByID 获取交易验证结果，
 * 使用 GetBlockByTxID 获取所在区块。
 *
 * 两份查询结果必须一致。
 */
export async function getLedgerTransaction(
    connection: FabricConnection,
    txId: string,
): Promise<LedgerTransaction> {

    validateTransactionId(txId);

    const operation = "GetTransactionByID";

    const raw = await evaluateQscc(

        connection,

        operation,

        [txId],
    );

    const processed = decodeResponse(
        operation,
        () => {

            const transaction =
                peer.ProcessedTransaction
                    .deserializeBinary(raw);

            const envelope =
                transaction.getTransactionenvelope();

            if (!envelope) {

                throw new Error(
                    "Missing transaction envelope",
                );
            }

            const header =
                decodeChannelHeader(envelope);

            if (
                header.getTxId() !== txId ||
                header.getChannelId() !==
                    connection.info.channel_name
            ) {

                throw new Error(
                    "Transaction identity mismatch",
                );
            }

            return {

                tx_type:
                    transactionTypeName(
                        header.getType(),
                    ),

                validation_code:
                    transaction.getValidationcode(),
            };
        },
    );

    const block = await getBlockByTransactionId(

        connection,

        txId,
    );

    const matches = block.transactions.filter(

        (transaction) =>
            transaction.tx_id === txId,
    );

    if (
        matches.length !== 1 ||
        matches[0].validation_code !==
            processed.validation_code ||
        matches[0].tx_type !== processed.tx_type
    ) {

        throw new LedgerQueryError(

            "INVALID_RESPONSE",

            operation,

            "交易查询结果与区块记录不一致",
        );
    }

    return Object.freeze({

        tx_id:
            txId,

        channel:
            connection.info.channel_name,

        block_number:
            block.block_number,

        tx_type:
            processed.tx_type,

        validation_code:
            processed.validation_code,

        validation_status:
            mapLedgerValidationCode(
                processed.validation_code,
            ),
    });
}