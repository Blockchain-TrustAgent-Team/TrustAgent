/**
 * Gateway Bearer Token 身份认证。
 *
 * Token 与 Actor 一一绑定。
 * 不根据请求体中的 actor_id、role、org_id
 * 或 MSP ID 选择签名身份。
 */

import {
    createHash,
    timingSafeEqual,
} from "node:crypto";

import type {
    Environment,
} from "../config";

import {
    RUNTIME_PRINCIPALS,
    findPrincipalByActor,
    type GatewayPrincipal,
} from "./principal";


export type AuthenticationErrorCode =
    | "UNAUTHENTICATED"
    | "INVALID_AUTH_CONFIGURATION";


export class AuthenticationError extends Error {

    public readonly code: AuthenticationErrorCode;

    public constructor(
        code: AuthenticationErrorCode,
        message: string,
    ) {

        super(message);

        this.name = "AuthenticationError";

        this.code = code;
    }
}


interface TokenBinding {

    readonly digest: Buffer;

    readonly principal: GatewayPrincipal;
}


/**
 * Token 配置对象。
 *
 * key 为 Actor ID；
 * value 为该 Actor 独占的访问 Token。
 */
export type ActorTokenConfig =
    Readonly<Record<string, string>>;


/**
 * Token 格式要求。
 *
 * 使用至少 32 字符的可打印 ASCII Token，
 * 不允许空白字符及逗号。
 */
function isValidToken(
    value: unknown,
): value is string {

    return (

        typeof value === "string" &&

        value.length >= 32 &&

        value.length <= 512 &&

        /^[\x21-\x7e]+$/.test(value) &&

        !value.includes(",")
    );
}


function hashToken(
    token: string,
): Buffer {

    return createHash("sha256")

        .update(token, "utf8")

        .digest();
}


function invalidConfiguration(
    message: string,
): AuthenticationError {

    return new AuthenticationError(

        "INVALID_AUTH_CONFIGURATION",

        message,
    );
}


function unauthenticated():
    AuthenticationError {

    return new AuthenticationError(

        "UNAUTHENTICATED",

        "缺少有效的 Gateway 访问凭证",
    );
}


/**
 * 从环境变量读取 Actor Token 映射。
 *
 * GATEWAY_ACTOR_TOKENS 必须是 JSON 对象。
 *
 * 本配置仅供 Gateway Router 使用，
 * 不应挂载到全部签名实例。
 */
export function readActorTokenConfig(
    env: Environment = process.env,
): ActorTokenConfig {

    const raw = env.GATEWAY_ACTOR_TOKENS;

    if (!raw) {

        throw invalidConfiguration(

            "缺少 GATEWAY_ACTOR_TOKENS 配置",
        );
    }

    let parsed: unknown;

    try {

        parsed = JSON.parse(raw);

    } catch {

        throw invalidConfiguration(

            "GATEWAY_ACTOR_TOKENS 必须为有效 JSON",
        );
    }

    if (
        typeof parsed !== "object" ||
        parsed === null ||
        Array.isArray(parsed)
    ) {

        throw invalidConfiguration(

            "GATEWAY_ACTOR_TOKENS 必须为 JSON 对象",
        );
    }

    const result: Record<string, string> =
        Object.create(null);

    for (
        const [actorId, token] of
        Object.entries(parsed)
    ) {

        if (!findPrincipalByActor(actorId)) {

            throw invalidConfiguration(

                "Token 配置包含未知运行时身份",
            );
        }

        if (!isValidToken(token)) {

            throw invalidConfiguration(

                "Token 格式或长度无效",
            );
        }

        result[actorId] = token;
    }

    return Object.freeze(result);
}


/**
 * Gateway 外部访问认证器。
 *
 * 初始化后只保存 Token SHA-256 摘要，
 * 不保存原始 Token 映射对象。
 */
export class GatewayAuthenticator {

    private readonly bindings:
        readonly TokenBinding[];


    public constructor(
        config: ActorTokenConfig,
    ) {

        if (
            typeof config !== "object" ||
            config === null ||
            Array.isArray(config)
        ) {

            throw invalidConfiguration(

                "Actor Token 配置格式无效",
            );
        }

        const bindings: TokenBinding[] = [];

        const seenDigests = new Set<string>();

        for (
            const [actorId, token] of
            Object.entries(config)
        ) {

            const principal =
                findPrincipalByActor(actorId);

            if (!principal) {

                throw invalidConfiguration(

                    "Token 配置包含未知运行时身份",
                );
            }

            if (!isValidToken(token)) {

                throw invalidConfiguration(

                    "Token 格式或长度无效",
                );
            }

            const digest = hashToken(token);

            const digestHex =
                digest.toString("hex");

            if (seenDigests.has(digestHex)) {

                throw invalidConfiguration(

                    "不同 Actor 禁止共用访问 Token",
                );
            }

            seenDigests.add(digestHex);

            bindings.push({

                digest,

                principal,
            });
        }

        if (
            bindings.length !==
            RUNTIME_PRINCIPALS.length
        ) {

            throw invalidConfiguration(

                "必须为全部运行时身份配置独立 Token",
            );
        }

        this.bindings =
            Object.freeze(bindings);
    }


    /**
     * 验证 HTTP Authorization Header。
     *
     * 不接受多个 Authorization 值，
     * 不接受 Query String 或请求体中的 Token。
     */
    public authenticate(
        authorization:
            string | readonly string[] | undefined,
    ): GatewayPrincipal {

        if (
            typeof authorization !== "string" ||
            authorization.length > 1024
        ) {

            throw unauthenticated();
        }

        const match =
            /^Bearer ([^\s,]+)$/i.exec(
                authorization,
            );

        if (
            !match ||
            !isValidToken(match[1])
        ) {

            throw unauthenticated();
        }

        const suppliedDigest =
            hashToken(match[1]);

        let matched:
            GatewayPrincipal | undefined;

        // 遍历全部绑定，不在首次匹配时提前返回。
        for (const binding of this.bindings) {

            if (
                timingSafeEqual(

                    suppliedDigest,

                    binding.digest,
                )
            ) {

                matched = binding.principal;
            }
        }

        if (!matched) {

            throw unauthenticated();
        }

        return matched;
    }
}