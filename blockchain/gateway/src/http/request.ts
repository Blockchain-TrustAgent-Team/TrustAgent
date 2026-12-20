/**
 * Gateway 对外 HTTP 请求解析。
 *
 * 不负责业务路由及链码参数转换。
 */

import type {
    IncomingMessage,
} from "node:http";

import {
    randomUUID,
} from "node:crypto";

import {
    TextDecoder,
} from "node:util";

import {
    GatewayHttpError,
} from "./errors";


export const MAX_HTTP_BODY_BYTES =
    256 * 1024;

export const MAX_HTTP_URL_LENGTH =
    4096;

export const MAX_JSON_DEPTH =
    32;


const IDENTIFIER_PATTERN =
    /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

const REQUEST_ID_PATTERN =
    /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;

const IDEMPOTENCY_KEY_PATTERN =
    /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;


const FORBIDDEN_OBJECT_KEYS = new Set([

    "__proto__",

    "constructor",

    "prototype",
]);


export type HttpJsonObject =
    Record<string, unknown>;


export interface ParsedHttpRequest {

    readonly method: string;

    readonly pathname: string;

    readonly query: URLSearchParams;

    readonly request_id: string;
}


/**
 * 从原始 Header 中读取唯一值。
 *
 * 防止重复 Authorization 或 Idempotency-Key
 * 被 Node.js 自动合并或丢弃。
 */
export function readSingleHeader(

    request: IncomingMessage,

    name: string,

): string | undefined {

    const target = name.toLowerCase();

    const values: string[] = [];

    for (
        let index = 0;
        index < request.rawHeaders.length;
        index += 2
    ) {

        if (
            request.rawHeaders[index].toLowerCase()
            === target
        ) {

            values.push(
                request.rawHeaders[index + 1],
            );
        }
    }

    if (values.length > 1) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return values[0];
}


/**
 * 读取请求关联 ID。
 *
 * 未提供时由 Gateway 生成。
 */
export function readRequestId(
    request: IncomingMessage,
): string {

    const value = readSingleHeader(
        request,
        "x-request-id",
    );

    if (value === undefined) {

        return randomUUID();
    }

    if (!REQUEST_ID_PATTERN.test(value)) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return value;
}


/**
 * 读取用户认证 Header。
 */
export function readAuthorization(
    request: IncomingMessage,
): string | undefined {

    return readSingleHeader(
        request,
        "authorization",
    );
}


/**
 * 写操作必须携带幂等 Key。
 *
 * Gateway 不自动生成新的业务幂等 Key。
 */
export function readIdempotencyKey(
    request: IncomingMessage,
): string {

    const value = readSingleHeader(
        request,
        "idempotency-key",
    );

    if (
        value === undefined ||
        !IDEMPOTENCY_KEY_PATTERN.test(value)
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return value;
}


/**
 * 解析 HTTP 方法、路径及查询参数。
 */
export function parseHttpRequest(
    request: IncomingMessage,
): ParsedHttpRequest {

    const rawUrl = request.url;

    if (
        typeof rawUrl !== "string" ||
        rawUrl.length === 0 ||
        rawUrl.length > MAX_HTTP_URL_LENGTH ||
        !rawUrl.startsWith("/") ||
        rawUrl.startsWith("//") ||
        rawUrl.includes("\\") ||
        rawUrl.includes("#") ||
        /[\x00-\x20\x7f]/.test(rawUrl) ||
        /%(?![0-9a-fA-F]{2})/.test(rawUrl)
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    const rawPath = rawUrl.split("?")[0];

    // 拒绝编码路径分隔符及路径穿越。
    if (
        /%(?:2f|5c|00)/i.test(rawPath)
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    for (const segment of rawPath.split("/")) {

        let decoded: string;

        try {

            decoded = decodeURIComponent(segment);

        } catch {

            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
        }

        if (
            decoded === "." ||
            decoded === ".." ||
            /[\x00-\x20\x7f]/.test(decoded)
        ) {

            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
        }
    }

    let parsed: URL;

    try {

        parsed = new URL(
            rawUrl,
            "http://gateway.internal",
        );

    } catch {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return {

        method:
            request.method ?? "",

        pathname:
            parsed.pathname,

        query:
            parsed.searchParams,

        request_id:
            readRequestId(request),
    };
}


/**
 * 校验并解码路径中的业务 ID。
 */
export function parsePathIdentifier(
    segment: string,
): string {

    let value: string;

    try {

        value = decodeURIComponent(segment);

    } catch {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    if (!IDENTIFIER_PATTERN.test(value)) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return value;
}


/**
 * 读取唯一查询参数。
 */
export function readQueryParameter(

    query: URLSearchParams,

    name: string,

): string | undefined {

    const values = query.getAll(name);

    if (values.length > 1) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return values[0];
}


/**
 * 校验查询参数中的非负安全整数。
 */
export function parseQueryInteger(

    value: string | undefined,

    minimum: number,

    maximum: number,

): number {

    if (
        value === undefined ||
        !/^(0|[1-9][0-9]*)$/.test(value)
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    const result = Number(value);

    if (
        !Number.isSafeInteger(result) ||
        result < minimum ||
        result > maximum
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return result;
}


/**
 * 校验 JSON 结构及数字安全性。
 */
function validateJsonValue(

    value: unknown,

    depth: number,

): void {

    if (depth > MAX_JSON_DEPTH) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    if (
        value === null ||
        typeof value === "string" ||
        typeof value === "boolean"
    ) {

        return;
    }

    if (typeof value === "number") {

        if (!Number.isSafeInteger(value)) {

            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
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

    if (typeof value === "object") {

        for (
            const [key, item]
            of Object.entries(value)
        ) {

            if (
                FORBIDDEN_OBJECT_KEYS.has(key)
            ) {

                throw new GatewayHttpError(
                    "INVALID_ARGUMENT",
                );
            }

            validateJsonValue(
                item,
                depth + 1,
            );
        }

        return;
    }

    throw new GatewayHttpError(
        "INVALID_ARGUMENT",
    );
}


/**
 * 解析并校验 JSON 对象请求体。
 */
export async function readJsonBody(
    request: IncomingMessage,
): Promise<HttpJsonObject> {

    const contentType = readSingleHeader(
        request,
        "content-type",
    );

    if (
        contentType === undefined ||
        !/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(
            contentType,
        )
    ) {

        throw new GatewayHttpError(
            "UNSUPPORTED_MEDIA_TYPE",
        );
    }

    const contentEncoding = readSingleHeader(
        request,
        "content-encoding",
    );

    if (
        contentEncoding !== undefined &&
        contentEncoding.toLowerCase() !== "identity"
    ) {

        throw new GatewayHttpError(
            "UNSUPPORTED_MEDIA_TYPE",
        );
    }

    const declaredLength = readSingleHeader(
        request,
        "content-length",
    );

    if (declaredLength !== undefined) {

        if (!/^[0-9]+$/.test(declaredLength)) {

            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
        }

        if (
            Number(declaredLength) >
            MAX_HTTP_BODY_BYTES
        ) {

            throw new GatewayHttpError(
                "PAYLOAD_TOO_LARGE",
            );
        }
    }

    const chunks: Buffer[] = [];

    let total = 0;

    for await (
        const chunk of request.iterator({
            destroyOnReturn: false,
        })
    ) {

        const buffer = Buffer.isBuffer(chunk)
            ? chunk
            : Buffer.from(chunk);

        total += buffer.length;

        if (total > MAX_HTTP_BODY_BYTES) {

            request.pause();

            throw new GatewayHttpError(
                "PAYLOAD_TOO_LARGE",
            );
        }

        chunks.push(buffer);
    }

    let parsed: unknown;

    try {

        const decoder = new TextDecoder(
            "utf-8",
            { fatal: true },
        );

        parsed = JSON.parse(

            decoder.decode(
                Buffer.concat(chunks),
            ),
        );

    } catch {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    if (
        parsed === null ||
        typeof parsed !== "object" ||
        Array.isArray(parsed)
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    validateJsonValue(parsed, 0);

    return parsed as HttpJsonObject;
}


/**
 * 路径参数优先作为可信业务定位信息。
 *
 * 请求体中出现同名字段时必须一致，
 * 不允许静默覆盖冲突值。
 */
export function mergePathFields(

    body: HttpJsonObject,

    fields: Readonly<Record<string, string | number>>,

): HttpJsonObject {

    const result = { ...body };

    for (
        const [key, value]
        of Object.entries(fields)
    ) {

        if (
            FORBIDDEN_OBJECT_KEYS.has(key)
        ) {

            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
        }

        if (
            Object.prototype.hasOwnProperty.call(
                result,
                key,
            ) &&
            result[key] !== value
        ) {

            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
        }

        result[key] = value;
    }

    return result;
}