/**
 * Gateway Router 调用独立签名实例的客户端。
 *
 * 不持有 Fabric 证书或私钥。
 */

import {
    randomUUID,
} from "node:crypto";

import type {
    GatewayPrincipal,
} from "../auth/principal";

import {
    assertOperationAllowed,
    PermissionDeniedError,
} from "../auth/permissions";

import type {
    SignerRouteConfig,
} from "./config";

import {
    parseSignerRequest,
    type SignerRequest,
} from "./protocol";


export class SignerClientError extends Error {

    public constructor(

        public readonly code: string,

        message: string,

        public readonly tx_id: string | null = null,

        public readonly http_status: number = 503,

        cause?: unknown,
    ) {

        super(message, { cause });

        this.name = "SignerClientError";
    }
}


const MAX_RESPONSE_BYTES =
    16 * 1024 * 1024;


async function readResponse(
    response: Response,
): Promise<unknown> {

    if (!response.body) {

        throw new SignerClientError(

            "INVALID_SIGNER_RESPONSE",

            "Missing signer response body",
        );
    }

    const reader =
        response.body.getReader();

    const chunks: Buffer[] = [];

    let total = 0;

    try {

        while (true) {

            const item =
                await reader.read();

            if (item.done) {

                break;
            }

            total += item.value.byteLength;

            if (
                total > MAX_RESPONSE_BYTES
            ) {

                await reader.cancel();

                throw new SignerClientError(

                    "INVALID_SIGNER_RESPONSE",

                    "Signer response exceeds limit",
                );
            }

            chunks.push(
                Buffer.from(item.value),
            );
        }

        return JSON.parse(

            new TextDecoder(

                "utf-8",

                { fatal: true },

            ).decode(
                Buffer.concat(chunks),
            ),
        );

    } finally {

        reader.releaseLock();
    }
}


function isObject(
    value: unknown,
): value is Record<string, unknown> {

    return (

        typeof value === "object" &&

        value !== null &&

        !Array.isArray(value)
    );
}


export class SignerClient {

    private readonly routes =
        new Map<string, SignerRouteConfig>();


    public constructor(

        routes: readonly SignerRouteConfig[],

        private readonly timeoutMs = 30_000,
    ) {

        if (
            !Number.isSafeInteger(timeoutMs) ||
            timeoutMs < 100 ||
            timeoutMs > 120_000
        ) {

            throw new Error(
                "Invalid signer client timeout",
            );
        }

        for (const route of routes) {

            if (
                this.routes.has(
                    route.principal.signer_id,
                )
            ) {

                throw new Error(
                    "Duplicate signer route",
                );
            }

            this.routes.set(

                route.principal.signer_id,

                route,
            );
        }
    }


    /**
     * 根据可信认证主体选择签名实例。
     */
    public async execute(

        principal: GatewayPrincipal,

        request: SignerRequest,

    ): Promise<unknown> {

        const parsed =
            parseSignerRequest(request);

        assertOperationAllowed(

            principal,

            parsed.operation,
        );

        if (
            parsed.actor_id !==
            principal.actor_id
        ) {

            throw new PermissionDeniedError(
                parsed.operation,
            );
        }

        const route =
            this.routes.get(
                principal.signer_id,
            );

        if (
            !route ||
            route.principal.actor_id !==
                principal.actor_id ||
            route.principal.msp_id !==
                principal.msp_id ||
            route.principal.role !==
                principal.role
        ) {

            throw new SignerClientError(

                "SIGNER_UNAVAILABLE",

                "Matching signer route unavailable",
            );
        }

        let response: Response;

        let body: unknown;

        try {

            response = await fetch(

                `${route.base_url}/internal/execute`,

                {

                    method: "POST",

                    headers: {

                        "Authorization":
                            `Bearer ${route.internal_token}`,

                        "Content-Type":
                            "application/json",
                    },

                    body:
                        JSON.stringify(parsed),

                    redirect:
                        "error",

                    signal:
                        AbortSignal.timeout(
                            this.timeoutMs,
                        ),
                },
            );

            body =
                await readResponse(response);

        } catch (error) {

            if (
                error instanceof SignerClientError
            ) {

                throw error;
            }

            // 不自动重试。
            // 写请求可能已被签名实例接收或提交。
            throw new SignerClientError(

                "SIGNER_UNAVAILABLE",

                "Signer communication failed",

                null,

                503,

                error,
            );
        }

        if (
            !isObject(body) ||
            body.protocol_version !== 1 ||
            typeof body.request_id !== "string"
        ) {

            throw new SignerClientError(

                "INVALID_SIGNER_RESPONSE",

                "Invalid signer response envelope",
            );
        }

        if (
            response.ok &&
            body.ok === true &&
            body.request_id === parsed.request_id &&
            Object.prototype.hasOwnProperty.call(
                body,
                "data",
            )
        ) {

            return body.data;
        }

        if (
            !response.ok &&
            body.ok === false &&
            isObject(body.error) &&
            typeof body.error.code === "string" &&
            typeof body.error.message === "string"
        ) {

            const txId =
                typeof body.error.tx_id === "string" &&
                /^[a-f0-9]{64}$/.test(
                    body.error.tx_id,
                )

                    ? body.error.tx_id

                    : null;

            throw new SignerClientError(

                body.error.code,

                "Signer rejected or could not complete request",

                txId,

                response.status,
            );
        }

        throw new SignerClientError(

            "INVALID_SIGNER_RESPONSE",

            "Unexpected signer response",
        );
    }


    /**
     * 生成内部请求 ID。
     */
    public newRequestId(): string {

        return randomUUID();
    }
}