/**
 * 独立签名实例及 Router 路由配置。
 *
 * 签名实例只读取自己的内部通信凭证。
 * Router 读取各实例的访问地址及通信凭证，
 * 但不读取任何 Fabric 私钥。
 */

import {
    createHash,
    timingSafeEqual,
} from "node:crypto";

import {
    isAbsolute,
    resolve,
} from "node:path";

import {
    PROJECT_ROOT,
    readFabricConnectionConfig,
    type Environment,
} from "../config";

import type {
    FabricConnectionConfig,
} from "../types/fabric";

import {
    RUNTIME_PRINCIPALS,
    findPrincipalBySigner,
    matchesFabricPrincipal,
    type GatewayPrincipal,
} from "../auth/principal";


export class SignerConfigurationError
    extends Error {

    public constructor(message: string) {

        super(message);

        this.name =
            "SignerConfigurationError";
    }
}


export interface SignerRuntimeConfig {

    readonly principal: GatewayPrincipal;

    readonly fabric: FabricConnectionConfig;

    readonly host: string;

    readonly port: number;

    readonly internal_token: string;

    readonly storage_dir: string;
}


export interface SignerRouteConfig {

    readonly principal: GatewayPrincipal;

    readonly base_url: string;

    readonly internal_token: string;
}


function fail(
    message: string,
): never {

    throw new SignerConfigurationError(
        message,
    );
}


function required(
    env: Environment,
    name: string,
): string {

    const value = env[name];

    if (
        typeof value !== "string" ||
        value.trim() === ""
    ) {

        return fail(`缺少配置 ${name}`);
    }

    return value.trim();
}


/**
 * 内部通信 Token 固定使用 32 字节随机数
 * 对应的 64 位小写十六进制字符串。
 */
function isInternalToken(
    value: unknown,
): value is string {

    return (

        typeof value === "string" &&

        /^[a-f0-9]{64}$/.test(value)
    );
}


function readInternalToken(
    value: unknown,
): string {

    if (!isInternalToken(value)) {

        return fail("内部通信 Token 格式无效");
    }

    return value;
}


function readPort(
    value: string,
): number {

    if (!/^[0-9]+$/.test(value)) {

        return fail("签名服务端口格式无效");
    }

    const port = Number(value);

    if (
        !Number.isSafeInteger(port) ||
        port < 1 ||
        port > 65535
    ) {

        return fail("签名服务端口超出范围");
    }

    return port;
}


/**
 * 读取单个签名实例的配置。
 *
 * 不允许实例配置与预先定义的身份目录不一致。
 */
export function readSignerRuntimeConfig(
    env: Environment = process.env,
): SignerRuntimeConfig {

    const signerId = required(
        env,
        "SIGNER_ID",
    );

    const principal =
        findPrincipalBySigner(signerId);

    if (!principal) {

        return fail("未知运行时签名实例");
    }

    const fabric =
        readFabricConnectionConfig(env);

    if (
        !matchesFabricPrincipal(
            principal,
            fabric.identity,
        )
    ) {

        return fail(
            "签名实例与 Fabric 身份配置不一致",
        );
    }

    const host =
        env.SIGNER_HOST ?? "127.0.0.1";

    if (
        host !== "127.0.0.1" &&
        host !== "0.0.0.0"
    ) {

        return fail("签名服务监听地址无效");
    }

    const port = readPort(

        env.SIGNER_PORT ?? "3100",
    );

    const internalToken =
        readInternalToken(
            env.SIGNER_INTERNAL_TOKEN,
        );

    const storagePath = required(

        env,

        "SIGNER_STORAGE_DIR",
    );

    const storageDir = isAbsolute(
        storagePath,
    )

        ? resolve(storagePath)

        : resolve(
            PROJECT_ROOT,
            storagePath,
        );

    return Object.freeze({

        principal,

        fabric,

        host,

        port,

        internal_token: internalToken,

        storage_dir: storageDir,
    });
}


/**
 * 验证内部服务地址。
 *
 * 允许 Docker 内部 HTTP 服务，
 * 以及后续部署使用的 HTTPS 服务。
 *
 * 禁止 URL 中携带用户名、密码、
 * 查询参数、路径或片段。
 */
function validateBaseUrl(
    value: unknown,
): string {

    if (
        typeof value !== "string" ||
        value.length > 512
    ) {

        return fail("签名实例访问地址无效");
    }

    let url: URL;

    try {

        url = new URL(value);

    } catch {

        return fail("签名实例访问地址无效");
    }

    if (
        (
            url.protocol !== "http:" &&
            url.protocol !== "https:"
        ) ||
        !url.hostname ||
        url.username ||
        url.password ||
        url.search ||
        url.hash ||
        url.pathname !== "/"
    ) {

        return fail("签名实例访问地址格式无效");
    }

    return url.origin;
}


/**
 * Router 读取九个签名实例的路由配置。
 *
 * GATEWAY_SIGNER_ROUTES 为 JSON 对象：
 *
 * signer_id -> {
 *     base_url,
 *     internal_token
 * }
 */
export function readSignerRoutes(
    env: Environment = process.env,
): readonly SignerRouteConfig[] {

    const raw = required(

        env,

        "GATEWAY_SIGNER_ROUTES",
    );

    let parsed: unknown;

    try {

        parsed = JSON.parse(raw);

    } catch {

        return fail(
            "GATEWAY_SIGNER_ROUTES 必须为有效 JSON",
        );
    }

    if (
        typeof parsed !== "object" ||
        parsed === null ||
        Array.isArray(parsed)
    ) {

        return fail("签名路由配置必须为 JSON 对象");
    }

    const routes: SignerRouteConfig[] = [];

    const seenUrls = new Set<string>();

    const seenTokens = new Set<string>();

    for (
        const [signerId, value] of
        Object.entries(parsed)
    ) {

        const principal =
            findPrincipalBySigner(signerId);

        if (!principal) {

            return fail("路由包含未知签名实例");
        }

        if (
            typeof value !== "object" ||
            value === null ||
            Array.isArray(value)
        ) {

            return fail("签名实例路由格式无效");
        }

        const route =
            value as Record<string, unknown>;

        const keys = Object.keys(route);

        if (
            keys.length !== 2 ||
            !keys.includes("base_url") ||
            !keys.includes("internal_token")
        ) {

            return fail("签名实例路由字段无效");
        }

        const baseUrl =
            validateBaseUrl(route.base_url);

        const token =
            readInternalToken(
                route.internal_token,
            );

        if (seenUrls.has(baseUrl)) {

            return fail("签名实例访问地址重复");
        }

        if (seenTokens.has(token)) {

            return fail("签名实例内部 Token 重复");
        }

        seenUrls.add(baseUrl);

        seenTokens.add(token);

        routes.push(

            Object.freeze({

                principal,

                base_url: baseUrl,

                internal_token: token,
            }),
        );
    }

    if (
        routes.length !==
        RUNTIME_PRINCIPALS.length
    ) {

        return fail("签名实例路由配置不完整");
    }

    return Object.freeze(routes);
}


/**
 * 验证 Router 提供的内部访问凭证。
 *
 * 不接受外部用户 Token 代替内部 Token。
 */
export class InternalSignerAuthenticator {

    private readonly expectedDigest: Buffer;

    public constructor(token: string) {

        const validToken =
            readInternalToken(token);

        this.expectedDigest = createHash(
            "sha256",
        )

            .update(validToken, "utf8")

            .digest();
    }


    public authenticate(
        authorization:
            string | readonly string[] | undefined,
    ): boolean {

        if (
            typeof authorization !== "string"
        ) {

            return false;
        }

        const match =
            /^Bearer ([a-f0-9]{64})$/i.exec(
                authorization,
            );

        if (
            !match ||
            !isInternalToken(match[1])
        ) {

            return false;
        }

        const actualDigest = createHash(
            "sha256",
        )

            .update(match[1], "utf8")

            .digest();

        return timingSafeEqual(

            actualDigest,

            this.expectedDigest,
        );
    }
}