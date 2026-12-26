/**
 * 解析 Fabric SDK 返回的结构化链码业务错误。
 *
 * 不根据普通异常文本中的关键词推断业务错误。
 * 不向调用方暴露 Peer 地址、证书路径或原始异常。
 */

export const CHAINCODE_ERRORS = Object.freeze({

    INVALID_ARGUMENT: {
        status: 400,
        message: "Invalid business argument",
    },

    FORBIDDEN: {
        status: 403,
        message: "Business operation forbidden",
    },

    NOT_FOUND: {
        status: 404,
        message: "Business record not found",
    },

    CONFLICT: {
        status: 409,
        message: "Business record conflict",
    },

    PRICE_CHANGED: {
        status: 409,
        message: "Agent price changed",
    },

    INVALID_STATE: {
        status: 409,
        message: "Invalid business state",
    },

    HASH_MISMATCH: {
        status: 422,
        message: "Business hash mismatch",
    },

    DEPENDENCY_UNAVAILABLE: {
        status: 503,
        message: "Business dependency unavailable",
    },

    INTEGRATION_ERROR: {
        status: 500,
        message: "Chaincode integration error",
    },

} as const);


export type ChaincodeErrorCode =
    keyof typeof CHAINCODE_ERRORS;


export interface ChaincodeBusinessError {

    readonly code: ChaincodeErrorCode;

    readonly status: number;

    readonly message: string;
}


function parseStructuredMessage(
    value: unknown,
): ChaincodeErrorCode | null {

    if (
        typeof value !== "string" ||
        Buffer.byteLength(value, "utf8") > 16384
    ) {
        return null;
    }

    const text = value.trim().replace(/^chaincode response [45]\d{2}, /, "").trim();

    if (
        !text.startsWith("{") ||
        !text.endsWith("}")
    ) {
        return null;
    }

    try {

        const parsed: unknown = JSON.parse(text);

        if (
            typeof parsed !== "object" ||
            parsed === null ||
            Array.isArray(parsed)
        ) {
            return null;
        }

        const object =
            parsed as Record<string, unknown>;

        if (
            Object.keys(object).length !== 2 ||
            !Object.hasOwn(object, "error") ||
            !Object.hasOwn(object, "message") ||
            typeof object.error !== "string" ||
            typeof object.message !== "string" ||
            !object.message.trim() ||
            !Object.hasOwn(
                CHAINCODE_ERRORS,
                object.error,
            )
        ) {
            return null;
        }

        return object.error as ChaincodeErrorCode;

    } catch {

        return null;
    }
}


/**
 * 仅解析 SDK 异常及其 details 中的完整 JSON。
 *
 * 如果多个 Peer 返回不同业务错误，
 * 不任意选择其中一个错误。
 */
export function extractChaincodeBusinessError(
    error: unknown,
): ChaincodeBusinessError | null {

    if (
        typeof error !== "object" ||
        error === null
    ) {
        return null;
    }

    const object =
        error as Record<string, unknown>;

    const codes = new Set<ChaincodeErrorCode>();

    function collect(value: unknown): void {

        const code = parseStructuredMessage(value);

        if (code !== null) {
            codes.add(code);
        }
    }

    collect(object.message);

    if (typeof object.details === "string") {

        collect(object.details);

    } else if (Array.isArray(object.details)) {

        if (object.details.length > 64) {
            return null;
        }

        for (const detail of object.details) {

            if (
                typeof detail !== "object" ||
                detail === null
            ) {
                return null;
            }

            const code = parseStructuredMessage(
                (detail as Record<string, unknown>)
                    .message,
            );

            // 无法识别的 Peer 错误可能代表通信故障。
            // 不将混合错误强行解释为确定业务错误。
            if (code === null) {
                return null;
            }

            codes.add(code);
        }
    }

    if (codes.size !== 1) {
        return null;
    }

    const code = [...codes][0];

    const definition = CHAINCODE_ERRORS[code];

    return Object.freeze({

        code,

        status: definition.status,

        message: definition.message,
    });
}