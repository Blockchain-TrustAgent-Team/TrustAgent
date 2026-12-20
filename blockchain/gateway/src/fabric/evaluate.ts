/**
 * Fabric 链码只读查询模块。
 *
 * 使用 Gateway SDK evaluateTransaction，
 * 不执行交易提交，不产生新的账本区块。
 */

import { TextDecoder } from "node:util";

import type {
    FabricConnection,
} from "./connection";

import {
    EVALUATE_OPERATIONS,
    isEvaluateOperation,
    type EvaluateOperation,
} from "./contract";


/**
 * 查询失败的内部分类。
 */
export type FabricEvaluateErrorCode =
    | "OPERATION_NOT_ALLOWED"
    | "INVALID_ARGUMENT"
    | "EVALUATE_FAILED"
    | "INVALID_RESPONSE"
    | "IDENTITY_MISMATCH";


/**
 * Fabric 查询异常。
 *
 * cause 保留原始异常供后续错误适配使用，
 * HTTP 层不得直接序列化或返回原始异常。
 */
export class FabricEvaluateError extends Error {

    public readonly code: FabricEvaluateErrorCode;

    public readonly operation: string;

    public constructor(
        code: FabricEvaluateErrorCode,
        operation: string,
        message: string,
        cause?: unknown,
    ) {

        super(message, { cause });

        this.name = "FabricEvaluateError";

        this.code = code;

        this.operation = operation;
    }
}


/**
 * JSON 对象形式的查询参数。
 */
export type FabricQueryPayload =
    Readonly<Record<string, unknown>>;


/**
 * 查询响应解码器。
 *
 * fatal 模式拒绝无效 UTF-8，
 * 避免损坏的字节被静默替换。
 */
const utf8Decoder = new TextDecoder(
    "utf-8",
    { fatal: true },
);


/**
 * 校验查询操作是否属于允许范围。
 */
function assertEvaluateOperation(
    operation: string,
): asserts operation is EvaluateOperation {

    if (!isEvaluateOperation(operation)) {

        throw new FabricEvaluateError(

            "OPERATION_NOT_ALLOWED",

            operation,

            "不允许执行该链码查询操作",
        );
    }
}


/**
 * 校验链码调用参数。
 *
 * GetCallerMSP 不接收参数；
 * 其他业务查询按照当前约定接收一个 JSON 字符串。
 */
function assertEvaluateArguments(
    operation: EvaluateOperation,
    args: readonly string[],
): void {

    const expectedCount =
        operation === EVALUATE_OPERATIONS.GET_CALLER_MSP
            ? 0
            : 1;

    if (
        args.length !== expectedCount ||
        args.some((argument) => typeof argument !== "string")
    ) {

        throw new FabricEvaluateError(

            "INVALID_ARGUMENT",

            operation,

            "链码查询参数数量或类型无效",
        );
    }

    if (expectedCount === 1) {

        try {

            const parsed: unknown = JSON.parse(args[0]);

            if (
                typeof parsed !== "object" ||
                parsed === null ||
                Array.isArray(parsed)
            ) {

                throw new Error(
                    "Query payload must be an object",
                );
            }

        } catch (error) {

            throw new FabricEvaluateError(

                "INVALID_ARGUMENT",

                operation,

                "链码查询参数必须为 JSON 对象",

                error,
            );
        }
    }
}


/**
 * 将查询参数转换为 JSON 字符串。
 *
 * 不允许 undefined、函数、BigInt、
 * 非有限数字或循环引用被静默转换。
 */
function serializeQueryPayload(
    operation: EvaluateOperation,
    payload: FabricQueryPayload,
): string {

    try {

        if (
            typeof payload !== "object" ||
            payload === null ||
            Array.isArray(payload)
        ) {

            throw new Error(
                "Query payload must be an object",
            );
        }

        const serialized = JSON.stringify(

            payload,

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

        if (typeof serialized !== "string") {

            throw new Error(
                "JSON serialization failed",
            );
        }

        if (
            Buffer.byteLength(
                serialized,
                "utf8",
            ) > 256 * 1024
        ) {

            throw new Error(
                "Query payload exceeds size limit",
            );
        }

        return serialized;

    } catch (error) {

        throw new FabricEvaluateError(

            "INVALID_ARGUMENT",

            operation,

            "无法序列化链码查询参数",

            error,
        );
    }
}


/**
 * 执行链码查询并返回原始响应字节。
 *
 * 只允许已声明的查询操作。
 */
export async function evaluateRaw(
    connection: FabricConnection,
    operation: EvaluateOperation,
    args: readonly string[] = [],
): Promise<Uint8Array> {

    assertEvaluateOperation(operation);

    assertEvaluateArguments(
        operation,
        args,
    );

    try {

        const contract = connection.getContract();

        return await contract.evaluateTransaction(

            operation,

            ...args,
        );

    } catch (error) {

        throw new FabricEvaluateError(

            "EVALUATE_FAILED",

            operation,

            "Fabric 链码查询失败",

            error,
        );
    }
}


/**
 * 执行链码查询并解码 UTF-8 文本。
 *
 * 不自动 trim 或修改链码返回内容。
 */
export async function evaluateText(
    connection: FabricConnection,
    operation: EvaluateOperation,
    args: readonly string[] = [],
): Promise<string> {

    const result = await evaluateRaw(

        connection,

        operation,

        args,
    );

    try {

        return utf8Decoder.decode(result);

    } catch (error) {

        throw new FabricEvaluateError(

            "INVALID_RESPONSE",

            operation,

            "链码响应不是有效 UTF-8",

            error,
        );
    }
}


/**
 * 执行 JSON 参数形式的业务查询。
 *
 * 返回 unknown，要求上层适配器验证响应结构，
 * 不通过 TypeScript 类型断言假装数据已经验证。
 */
export async function evaluateJson(
    connection: FabricConnection,
    operation: EvaluateOperation,
    payload: FabricQueryPayload,
): Promise<unknown> {

    assertEvaluateOperation(operation);

    if (
        operation === EVALUATE_OPERATIONS.GET_CALLER_MSP
    ) {

        throw new FabricEvaluateError(

            "INVALID_ARGUMENT",

            operation,

            "GetCallerMSP 不属于 JSON 查询接口",
        );
    }

    const argument = serializeQueryPayload(

        operation,

        payload,
    );

    const result = await evaluateText(

        connection,

        operation,

        [argument],
    );

    try {

        return JSON.parse(result) as unknown;

    } catch (error) {

        throw new FabricEvaluateError(

            "INVALID_RESPONSE",

            operation,

            "链码响应不是有效 JSON",

            error,
        );
    }
}


/**
 * 查询真实链码识别出的调用者 MSP。
 *
 * 用于签名实例启动验证，
 * 防止配置声明与链上实际身份归属不一致。
 */
export async function getCallerMsp(
    connection: FabricConnection,
): Promise<string> {

    const operation =
        EVALUATE_OPERATIONS.GET_CALLER_MSP;

    const actualMsp = await evaluateText(

        connection,

        operation,
    );

    const expectedMsp =
        connection.info.principal.msp_id;

    if (actualMsp !== expectedMsp) {

        throw new FabricEvaluateError(

            "IDENTITY_MISMATCH",

            operation,

            "链码返回的 MSP 与签名实例配置不一致",
        );
    }

    return actualMsp;
}