/**
 * Gateway 对外 HTTP 服务。
 */

import {
    createServer,
    type Server,
} from "node:http";

import { randomUUID } from "node:crypto";

import type {
    GatewayAuthenticator,
} from "../auth/authenticate";

import {
    assertOperationAllowed,
} from "../auth/permissions";

import type {
    SignerClient,
} from "../signer/client";

import type {
    GatewayRouter,
} from "./router";

import {
    HttpRequestContext,
} from "./context";

import {
    parseHttpRequest,
    readAuthorization,
    readRequestId,
} from "./request";

import {
    sendError,
    sendHealth,
} from "./response";

import {
    GatewayHttpError,
} from "./errors";


export interface GatewayServerDependencies {

    readonly authenticator: GatewayAuthenticator;

    readonly signerClient: SignerClient;

    readonly router: GatewayRouter;
}


export function createGatewayServer(

    dependencies: GatewayServerDependencies,

): Server {

    const {
        authenticator,
        signerClient,
        router,
    } = dependencies;

    return createServer(

        {
            maxHeaderSize: 16 * 1024,

            requestTimeout: 30_000,

            headersTimeout: 10_000,

            keepAliveTimeout: 5_000,
        },

        async (request, response) => {

            let requestId: string = randomUUID();

            try {

                requestId = readRequestId(request);

                const parsed = parseHttpRequest(request);

                // 使用已经确定的请求 ID，
                // 避免缺少 Header 时重复生成不同 ID。
                const normalized = {

                    ...parsed,

                    request_id: requestId,
                };

                if (normalized.pathname === "/health") {

                    if (normalized.method !== "GET") {

                        throw new GatewayHttpError(
                            "METHOD_NOT_ALLOWED",
                        );
                    }

                    if ([...normalized.query.keys()].length > 0) {

                        throw new GatewayHttpError(
                            "INVALID_ARGUMENT",
                        );
                    }

                    sendHealth(response, requestId);

                    return;
                }

                if (
                    !normalized.pathname.startsWith("/api/v1/")
                ) {

                    throw new GatewayHttpError("NOT_FOUND");
                }

                // 业务接口统一进行身份认证。
                const principal = authenticator.authenticate(

                    readAuthorization(request),
                );

                const matched = router.match(

                    normalized.method,

                    normalized.pathname,
                );

                assertOperationAllowed(

                    principal,

                    matched.route.operation,
                );

                const context = new HttpRequestContext(

                    request,

                    normalized,

                    principal,

                    matched.params,

                    signerClient,

                    matched.route.operation,
                );

                await matched.route.handler(
                    context,
                    response,
                );

                if (
                    !response.writableEnded &&
                    !response.destroyed
                ) {

                    throw new GatewayHttpError(
                        "INTERNAL_ERROR",
                    );
                }

            } catch (error) {

                if (
                    response.headersSent &&
                    !response.writableEnded
                ) {

                    response.destroy();

                    return;
                }

                sendError(
                    response,
                    requestId,
                    error,
                );
            }
        },
    );
}