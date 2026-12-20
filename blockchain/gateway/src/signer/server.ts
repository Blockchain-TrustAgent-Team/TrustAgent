/**
 * 独立签名实例 HTTP 服务。
 *
 * 仅提供内部操作接口，不作为公开业务 API。
 */

import {

    createServer,

    type IncomingMessage,

    type ServerResponse,

    type Server,

} from "node:http";

import {
    randomUUID,
} from "node:crypto";

import {
    TextDecoder,
} from "node:util";

import {
    InternalSignerAuthenticator,
    type SignerRuntimeConfig,
} from "./config";

import {
    MAX_SIGNER_BODY_BYTES,
    parseSignerRequest,
    signerSuccess,
    signerFailure,
    SignerProtocolError,
    type SignerResponse,
} from "./protocol";

import type {
    SignerDispatcher,
} from "./dispatcher";

import {
    PermissionDeniedError,
} from "../auth/permissions";

import {
    FabricSubmitError,
} from "../fabric/submit";

import {
    FabricEvaluateError,
} from "../fabric/evaluate";

import {
    extractChaincodeBusinessError,
} from "../fabric/chaincode-error";

import {
    LedgerQueryError,
} from "../fabric/ledger-query";

import {
    TransactionStoreError,
} from "../storage/transaction-store";

import {
    RequestHashError,
} from "../storage/request-hash";


class HttpInputError extends Error {

    public constructor(

        public readonly status: number,

        public readonly code: string,

        message: string,
    ) {

        super(message);

        this.name = "HttpInputError";
    }
}


function sendJson(

    response: ServerResponse,

    status: number,

    body: SignerResponse,

): void {

    const serialized =
        JSON.stringify(body);

    response.writeHead(status, {

        "Content-Type":
            "application/json; charset=utf-8",

        "Cache-Control":
            "no-store",

        "X-Content-Type-Options":
            "nosniff",

        "Content-Length":
            Buffer.byteLength(serialized),
    });

    response.end(serialized);
}


/**
 * 拒绝重复 Authorization Header。
 */
function singleAuthorization(
    request: IncomingMessage,
): string | undefined {

    const values: string[] = [];

    for (
        let index = 0;
        index < request.rawHeaders.length;
        index += 2
    ) {

        if (
            request.rawHeaders[index]
                .toLowerCase() === "authorization"
        ) {

            values.push(
                request.rawHeaders[index + 1],
            );
        }
    }

    return values.length === 1
        ? values[0]
        : undefined;
}


/**
 * 有大小限制的 JSON 请求读取。
 */
async function readJson(
    request: IncomingMessage,
): Promise<unknown> {

    const contentType =
        request.headers["content-type"];

    if (
        typeof contentType !== "string" ||
        !/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(
            contentType,
        )
    ) {

        throw new HttpInputError(

            415,

            "UNSUPPORTED_MEDIA_TYPE",

            "Expected application/json",
        );
    }

    const declaredLength =
        request.headers["content-length"];

    if (
        declaredLength !== undefined &&
        (
            !/^[0-9]+$/.test(declaredLength) ||
            Number(declaredLength) >
                MAX_SIGNER_BODY_BYTES
        )
    ) {

        throw new HttpInputError(

            413,

            "PAYLOAD_TOO_LARGE",

            "Request body exceeds limit",
        );
    }

    const chunks: Buffer[] = [];

    let total = 0;

    // 超过限制后退出迭代，但不立即销毁 socket，
    // 允许服务端返回 413。
    for await (
        const chunk of request.iterator({
            destroyOnReturn: false,
        })
    ) {

        const buffer =
            Buffer.isBuffer(chunk)
                ? chunk
                : Buffer.from(chunk);

        total += buffer.length;

        if (
            total > MAX_SIGNER_BODY_BYTES
        ) {

            request.pause();

            throw new HttpInputError(

                413,

                "PAYLOAD_TOO_LARGE",

                "Request body exceeds limit",
            );
        }

        chunks.push(buffer);
    }

    try {

        const decoder =
            new TextDecoder(
                "utf-8",
                { fatal: true },
            );

        return JSON.parse(

            decoder.decode(
                Buffer.concat(chunks),
            ),
        );

    } catch {

        throw new HttpInputError(

            400,

            "INVALID_JSON",

            "Invalid JSON request",
        );
    }
}


/**
 * 将内部异常转换为安全错误响应。
 *
 * 不返回 SDK 原始异常、堆栈或证书路径。
 */
function mapError(
    error: unknown,
): {

    status: number;

    code: string;

    message: string;

    tx_id: string | null;

} {

    if (error instanceof HttpInputError) {

        return {

            status: error.status,

            code: error.code,

            message: error.message,

            tx_id: null,
        };
    }

    if (
        error instanceof SignerProtocolError ||
        error instanceof RequestHashError
    ) {

        return {

            status: 400,

            code: error.code,

            message: "Invalid signer request",

            tx_id: null,
        };
    }

    if (
        error instanceof PermissionDeniedError
    ) {

        return {

            status: 403,

            code: "FORBIDDEN",

            message: "Operation is not permitted",

            tx_id: null,
        };
    }

    if (
        error instanceof TransactionStoreError
    ) {

        const status =
            error.code === "CONFLICT"
                ? 409
                : error.code === "INVALID_ARGUMENT"
                    ? 400
                    : 503;

        return {

            status,

            code: error.code,

            message:
                status === 409
                    ? "Idempotency conflict"
                    : "Transaction tracking request failed",

            tx_id: null,
        };
    }

    if (
        error instanceof FabricSubmitError
    ) {

        if (error.code === "ENDORSE_FAILED") {

            const businessError =
                extractChaincodeBusinessError(
                    error.cause,
                );

            if (businessError !== null) {

                return {
                    ...businessError,
                    tx_id: null,
                };
            }
        }

        return {

            status:
                error.code === "INVALID_ARGUMENT"
                    ? 400
                    : error.code === "OPERATION_NOT_ALLOWED"
                        ? 403
                        : 503,

            code: error.code,

            message:
                "Fabric transaction submission failed",

            tx_id: error.tx_id,
        };
    }

    if (
        error instanceof FabricEvaluateError &&
        error.code === "EVALUATE_FAILED"
    ) {

        const businessError =
            extractChaincodeBusinessError(
                error.cause,
            );

        if (businessError !== null) {

            return {
                ...businessError,
                tx_id: null,
            };
        }
    }

    if (
        error instanceof FabricEvaluateError ||
        error instanceof LedgerQueryError
    ) {

        return {

            status:
                error.code === "INVALID_ARGUMENT"
                    ? 400
                    : 503,

            code: error.code,

            message:
                "Fabric query failed",

            tx_id: null,
        };
    }

    return {

        status: 500,

        code: "INTERNAL_ERROR",

        message: "Signer internal error",

        tx_id: null,
    };
}


export function createSignerServer(

    config: SignerRuntimeConfig,

    dispatcher: SignerDispatcher,

): Server {

    const authenticator =
        new InternalSignerAuthenticator(
            config.internal_token,
        );

    const server = createServer(

        {

            maxHeaderSize:
                16 * 1024,

            requestTimeout:
                30_000,

            headersTimeout:
                10_000,

            keepAliveTimeout:
                5_000,
        },

        async (request, response) => {

            let requestId: string = randomUUID();

            try {

                if (
                    !authenticator.authenticate(
                        singleAuthorization(request),
                    )
                ) {

                    throw new HttpInputError(

                        401,

                        "UNAUTHENTICATED",

                        "Invalid internal credential",
                    );
                }

                if (
                    request.method === "GET" &&
                    request.url === "/internal/health"
                ) {

                    sendJson(

                        response,

                        200,

                        signerSuccess(

                            requestId,

                            {

                                status: "ok",

                                signer_id:
                                    config.principal.signer_id,

                                actor_id:
                                    config.principal.actor_id,
                            },
                        ),
                    );

                    return;
                }

                if (
                    request.url !== "/internal/execute"
                ) {

                    throw new HttpInputError(

                        404,

                        "NOT_FOUND",

                        "Internal endpoint not found",
                    );
                }

                if (request.method !== "POST") {

                    throw new HttpInputError(

                        405,

                        "METHOD_NOT_ALLOWED",

                        "Expected POST",
                    );
                }

                const parsed =
                    parseSignerRequest(

                        await readJson(request),
                    );

                requestId =
                    parsed.request_id;

                const result =
                    await dispatcher.dispatch(
                        parsed,
                    );

                sendJson(

                    response,

                    200,

                    signerSuccess(

                        requestId,

                        result,
                    ),
                );

            } catch (error) {

                if (
                    response.headersSent ||
                    response.destroyed
                ) {

                    response.destroy();

                    return;
                }

                const mapped =
                    mapError(error);

                // 错误请求不继续复用连接。
                response.setHeader(
                    "Connection",
                    "close",
                );

                sendJson(

                    response,

                    mapped.status,

                    signerFailure(

                        requestId,

                        mapped.code,

                        mapped.message,

                        mapped.tx_id,
                    ),
                );
            }
        },
    );

    return server;
}