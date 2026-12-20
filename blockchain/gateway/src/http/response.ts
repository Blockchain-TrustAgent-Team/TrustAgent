/**
 * Gateway 对外统一 HTTP 响应。
 */

import type {
    ServerResponse,
} from "node:http";

import {
    normalizeHttpError,
} from "./errors";


export interface GatewayResponse<T = unknown> {

    readonly code: number;

    readonly message: string;

    readonly data: T;

    readonly request_id: string;
}


export type SuccessHttpStatus =
    200 | 201 | 202;


/**
 * 构建成功响应。
 */
export function successResponse<T>(

    requestId: string,

    data: T,

    message = "success",

): GatewayResponse<T> {

    return {

        code: 0,

        message,

        data,

        request_id: requestId,
    };
}


/**
 * 构建安全错误响应。
 *
 * 不返回原始异常、堆栈、Token 或文件路径。
 */
export function errorResponse(

    requestId: string,

    error: unknown,

): {

    status: number;

    body: GatewayResponse<unknown>;

} {

    const normalized = normalizeHttpError(error);

    return {

        status:
            normalized.status,

        body: {

            code:
                normalized.code,

            message:
                normalized.message,

            data:
                normalized.tx_id === null
                    ? null
                    : {
                        tx_id: normalized.tx_id,
                    },

            request_id:
                requestId,
        },
    };
}


/**
 * 发送 JSON 响应。
 */
export function sendJson(

    response: ServerResponse,

    status: number,

    body: unknown,

    requestId: string,

): void {

    if (
        response.headersSent ||
        response.writableEnded ||
        response.destroyed
    ) {

        return;
    }

    const serialized = JSON.stringify(body);

    if (serialized === undefined) {

        throw new Error(
            "Response body is not serializable",
        );
    }

    response.writeHead(status, {

        "Content-Type":
            "application/json; charset=utf-8",

        "Content-Length":
            Buffer.byteLength(
                serialized,
                "utf8",
            ),

        "Cache-Control":
            "no-store",

        "X-Content-Type-Options":
            "nosniff",

        "X-Request-ID":
            requestId,
    });

    response.end(serialized);
}


/**
 * 发送统一成功响应。
 */
export function sendSuccess<T>(

    response: ServerResponse,

    requestId: string,

    data: T,

    status: SuccessHttpStatus = 200,

    message = "success",

): void {

    sendJson(

        response,

        status,

        successResponse(
            requestId,
            data,
            message,
        ),

        requestId,
    );
}


/**
 * 发送统一错误响应。
 */
export function sendError(

    response: ServerResponse,

    requestId: string,

    error: unknown,

): void {

    if (
        response.headersSent ||
        response.writableEnded ||
        response.destroyed
    ) {

        return;
    }

    const mapped = errorResponse(
        requestId,
        error,
    );

    response.setHeader(
        "Connection",
        "close",
    );

    if (mapped.status === 401) {

        response.setHeader(
            "WWW-Authenticate",
            "Bearer",
        );
    }

    sendJson(

        response,

        mapped.status,

        mapped.body,

        requestId,
    );
}


/**
 * 保持现有 dev.py 对 /health 的兼容性。
 *
 * 健康检查不使用业务 API 响应包装。
 */
export function sendHealth(

    response: ServerResponse,

    requestId: string,

): void {

    sendJson(

        response,

        200,

        {

            service: "blockchain-gateway",

            status: "ok",
        },

        requestId,
    );
}