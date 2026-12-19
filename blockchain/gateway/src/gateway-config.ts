/**
 * Gateway Router 运行配置。
 *
 * Router 不加载 Fabric 私钥或签名身份。
 */

import {
    readGatewayHttpConfig,
    type GatewayHttpConfig,
} from "./config";

import {
    GatewayAuthenticator,
    readActorTokenConfig,
} from "./auth/authenticate";

import {
    readSignerRoutes,
    type SignerRouteConfig,
} from "./signer/config";


export interface GatewayRuntimeConfig {

    readonly http: GatewayHttpConfig;

    readonly authenticator: GatewayAuthenticator;

    readonly signerRoutes: readonly SignerRouteConfig[];

    readonly signerTimeoutMs: number;
}


export function readGatewayRuntimeConfig(

    env: Readonly<Record<string, string | undefined>>
        = process.env,

): GatewayRuntimeConfig {

    const http = readGatewayHttpConfig(env);

    const authenticator = new GatewayAuthenticator(

        readActorTokenConfig(env),
    );

    const signerRoutes = readSignerRoutes(env);

    const timeoutValue =
        env.GATEWAY_SIGNER_TIMEOUT_MS ?? "8000";

    if (!/^[0-9]+$/.test(timeoutValue)) {

        throw new Error("Invalid signer timeout");
    }

    const signerTimeoutMs = Number(timeoutValue);

    if (
        !Number.isSafeInteger(signerTimeoutMs) ||
        signerTimeoutMs < 100 ||
        signerTimeoutMs > 120_000
    ) {

        throw new Error("Invalid signer timeout");
    }

    return Object.freeze({

        http,

        authenticator,

        signerRoutes,

        signerTimeoutMs,
    });
}