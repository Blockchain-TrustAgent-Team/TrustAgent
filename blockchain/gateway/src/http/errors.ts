/**
 * Gateway 对外 HTTP 错误定义。
 *
 * 内部 SDK 异常不得直接暴露给调用方。
 */

import {
    AuthenticationError,
} from "../auth/authenticate";

import {
    PermissionDeniedError,
} from "../auth/permissions";

import {
    SignerClientError,
} from "../signer/client";

import {
    SignerProtocolError,
} from "../signer/protocol";


/**
 * Gateway HTTP 层暂行错误码。
 *
 * 正式业务错误码在业务接口联调阶段统一确认。
 */
export const HTTP_ERRORS = Object.freeze({

    INVALID_ARGUMENT: {
        status: 400,
        code: 4000,
        message: "请求参数无效",
    },

    UNAUTHENTICATED: {
        status: 401,
        code: 4001,
        message: "身份认证失败",
    },

    FORBIDDEN: {
        status: 403,
        code: 4003,
        message: "无权执行该操作",
    },

    NOT_FOUND: {
        status: 404,
        code: 5004,
        message: "请求的资源不存在",
    },

    METHOD_NOT_ALLOWED: {
        status: 405,
        code: 4005,
        message: "请求方法不受支持",
    },

    CONFLICT: {
        status: 409,
        code: 4009,
        message: "请求与已有记录冲突",
    },

    PAYLOAD_TOO_LARGE: {
        status: 413,
        code: 4013,
        message: "请求体超过大小限制",
    },

    UNSUPPORTED_MEDIA_TYPE: {
        status: 415,
        code: 4015,
        message: "请求内容类型不受支持",
    },

    UNPROCESSABLE_ENTITY: {
        status: 422,
        code: 4022,
        message: "请求内容无法处理",
    },

    INTERNAL_ERROR: {
        status: 500,
        code: 5000,
        message: "Gateway 内部错误",
    },

    SERVICE_UNAVAILABLE: {
        status: 503,
        code: 5003,
        message: "区块链服务暂时不可用",
    },

} as const);


export type HttpErrorKind =
    keyof typeof HTTP_ERRORS;


export class GatewayHttpError extends Error {

    public readonly status: number;

    public readonly code: number;

    public readonly kind: HttpErrorKind;

    public readonly tx_id: string | null;

    public constructor(

        kind: HttpErrorKind,

        txId: string | null = null,

        cause?: unknown,
    ) {

        const definition = HTTP_ERRORS[kind];

        super(definition.message, { cause });

        this.name = "GatewayHttpError";

        this.kind = kind;

        this.status = definition.status;

        this.code = definition.code;

        this.tx_id =
            typeof txId === "string" &&
            /^[a-f0-9]{64}$/.test(txId)
                ? txId
                : null;
    }
}


/**
 * 将签名服务错误映射为公开 HTTP 错误。
 *
 * 不能仅凭通信失败认定交易 INVALID。
 */
function mapSignerError(
    error: SignerClientError,
): GatewayHttpError {

    const txId = error.tx_id;

    switch (error.code) {

        case "INVALID_ARGUMENT":
        case "INVALID_SIGNER_REQUEST":
        case "INVALID_JSON":

            return new GatewayHttpError(
                "INVALID_ARGUMENT",
                txId,
                error,
            );

        case "FORBIDDEN":
        case "OPERATION_NOT_ALLOWED":

            return new GatewayHttpError(
                "FORBIDDEN",
                txId,
                error,
            );

        case "NOT_FOUND":

            return new GatewayHttpError(
                "NOT_FOUND",
                txId,
                error,
            );

        case "CONFLICT":
        case "PRICE_CHANGED":
        case "INVALID_STATE":

            return new GatewayHttpError(
                "CONFLICT",
                txId,
                error,
            );

        case "HASH_MISMATCH":

            return new GatewayHttpError(
                "UNPROCESSABLE_ENTITY",
                txId,
                error,
            );

        case "PAYLOAD_TOO_LARGE":

            return new GatewayHttpError(
                "PAYLOAD_TOO_LARGE",
                txId,
                error,
            );

        case "INTERNAL_ERROR":
        case "INTEGRATION_ERROR":

            return new GatewayHttpError(
                "INTERNAL_ERROR",
                txId,
                error,
            );

        default:

            // 内部认证失败、通信失败、背书失败、
            // 提交状态不确定等均不能冒充链上失败。
            return new GatewayHttpError(
                "SERVICE_UNAVAILABLE",
                txId,
                error,
            );
    }
}


/**
 * 将内部异常转换为可公开的安全错误。
 */
export function normalizeHttpError(
    error: unknown,
): GatewayHttpError {

    if (error instanceof GatewayHttpError) {

        return error;
    }

    if (error instanceof AuthenticationError) {

        return new GatewayHttpError(

            error.code === "UNAUTHENTICATED"
                ? "UNAUTHENTICATED"
                : "INTERNAL_ERROR",

            null,

            error,
        );
    }

    if (error instanceof PermissionDeniedError) {

        return new GatewayHttpError(
            "FORBIDDEN",
            null,
            error,
        );
    }

    if (error instanceof SignerProtocolError) {

        return new GatewayHttpError(
            "INVALID_ARGUMENT",
            null,
            error,
        );
    }

    if (error instanceof SignerClientError) {

        return mapSignerError(error);
    }

    return new GatewayHttpError(
        "INTERNAL_ERROR",
        null,
        error,
    );
}