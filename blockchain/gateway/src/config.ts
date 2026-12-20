/**
 * Gateway 配置管理。
 *
 * 配置来源优先级：
 * 1. 进程环境变量；
 * 2. 项目根目录 .env。
 *
 * 不在模块导入时强制加载 Fabric 身份，
 * 避免影响普通 HTTP Router 和基础健康检查。
 */

import { isAbsolute, resolve } from "node:path";

import { config as loadDotenv } from "dotenv";

import {
    FABRIC_MSP_ROLES,
    type FabricConnectionConfig,
    type FabricIdentityConfig,
    type FabricMspId,
    type FabricRole,
    type FabricTimeoutConfig,
} from "./types/fabric";


export type Environment = Readonly<
    Record<string, string | undefined>
>;


/**
 * 项目根目录。
 *
 * 同时适用于：
 * blockchain/gateway/src
 * blockchain/gateway/dist
 */
export const PROJECT_ROOT = resolve(
    __dirname,
    "../../..",
);


/**
 * Gateway HTTP 服务配置。
 */
export interface GatewayHttpConfig {
    readonly host: string;
    readonly port: number;
}


/**
 * 配置错误。
 *
 * 错误信息只包含配置项名称和错误原因，
 * 不输出配置项中的敏感值。
 */
export class ConfigurationError extends Error {

    public readonly variable_name: string;

    public constructor(
        variableName: string,
        reason: string,
    ) {
        super(`${variableName}: ${reason}`);

        this.name = "ConfigurationError";
        this.variable_name = variableName;
    }
}


/**
 * 加载项目根目录 .env。
 *
 * 已存在的进程环境变量不会被覆盖。
 */
export function loadProjectEnvironment(): void {

    const result = loadDotenv({
        path: resolve(PROJECT_ROOT, ".env"),
        override: false,
        quiet: true,
    });

    if (result.error) {

        const error = result.error as NodeJS.ErrnoException;

        // 容器部署可以完全依赖进程环境变量，
        // 因此允许根目录 .env 不存在。
        if (error.code !== "ENOENT") {

            throw new ConfigurationError(
                ".env",
                "无法读取项目环境配置文件",
            );
        }
    }
}


/**
 * 读取必填字符串配置。
 */
function requiredString(
    env: Environment,
    name: string,
): string {

    const value = env[name]?.trim();

    if (!value) {

        throw new ConfigurationError(
            name,
            "缺少必填配置",
        );
    }

    return value;
}


/**
 * 读取带默认值的字符串配置。
 */
function optionalString(
    env: Environment,
    name: string,
    defaultValue: string,
): string {

    return env[name]?.trim() || defaultValue;
}


/**
 * 读取指定范围内的安全整数。
 */
function integerValue(
    env: Environment,
    name: string,
    defaultValue: number,
    minimum: number,
    maximum: number,
): number {

    const raw = env[name]?.trim();

    if (!raw) {
        return defaultValue;
    }

    if (!/^[0-9]+$/.test(raw)) {

        throw new ConfigurationError(
            name,
            "必须为十进制整数",
        );
    }

    const value = Number(raw);

    if (
        !Number.isSafeInteger(value) ||
        value < minimum ||
        value > maximum
    ) {

        throw new ConfigurationError(
            name,
            `必须在 ${minimum} 至 ${maximum} 范围内`,
        );
    }

    return value;
}


/**
 * 将相对路径解析为项目根目录下的绝对路径。
 */
function pathValue(
    env: Environment,
    name: string,
): string {

    const value = requiredString(env, name);

    if (isAbsolute(value)) {
        return resolve(value);
    }

    return resolve(PROJECT_ROOT, value);
}


/**
 * 校验 Fabric MSP ID。
 */
function mspIdValue(
    env: Environment,
): FabricMspId {

    const value = requiredString(
        env,
        "FABRIC_MSP_ID",
    );

    if (
        !Object.prototype.hasOwnProperty.call(
            FABRIC_MSP_ROLES,
            value,
        )
    ) {

        throw new ConfigurationError(
            "FABRIC_MSP_ID",
            "不属于 TrustAgent 四组织 MSP",
        );
    }

    return value as FabricMspId;
}


/**
 * 校验业务角色与 MSP 的对应关系。
 */
function roleValue(
    env: Environment,
    mspId: FabricMspId,
): FabricRole {

    const value = requiredString(
        env,
        "FABRIC_ROLE",
    );

    const allowedRoles: readonly string[] =
        FABRIC_MSP_ROLES[mspId];

    if (!allowedRoles.includes(value)) {

        throw new ConfigurationError(
            "FABRIC_ROLE",
            "业务角色与 MSP 不匹配",
        );
    }

    if (value === "INITIALIZER") {

        throw new ConfigurationError(
            "FABRIC_ROLE",
            "日常 Gateway 签名实例禁止使用初始化身份",
        );
    }

    return value as FabricRole;
}


/**
 * 校验业务 Actor ID 格式。
 */
function actorIdValue(
    env: Environment,
): string {

    const value = requiredString(
        env,
        "FABRIC_ACTOR_ID",
    );

    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(value)) {

        throw new ConfigurationError(
            "FABRIC_ACTOR_ID",
            "Actor ID 格式无效",
        );
    }

    return value;
}


/**
 * 校验 Fabric Peer 地址。
 *
 * 当前支持 hostname:port 或 IPv4:port。
 */
function peerEndpointValue(
    env: Environment,
): string {

    const value = requiredString(
        env,
        "FABRIC_PEER_ENDPOINT",
    );

    const match = /^([A-Za-z0-9.-]+):([0-9]+)$/.exec(
        value,
    );

    if (!match) {

        throw new ConfigurationError(
            "FABRIC_PEER_ENDPOINT",
            "必须使用 host:port 格式",
        );
    }

    const port = Number(match[2]);

    if (
        !Number.isSafeInteger(port) ||
        port < 1 ||
        port > 65535
    ) {

        throw new ConfigurationError(
            "FABRIC_PEER_ENDPOINT",
            "端口号无效",
        );
    }

    return value;
}


/**
 * 校验 TLS 主机名。
 */
function peerHostAliasValue(
    env: Environment,
): string {

    const value = requiredString(
        env,
        "FABRIC_PEER_HOST_ALIAS",
    );

    if (!/^[A-Za-z0-9][A-Za-z0-9.-]*$/.test(value)) {

        throw new ConfigurationError(
            "FABRIC_PEER_HOST_ALIAS",
            "TLS 主机名格式无效",
        );
    }

    return value;
}


/**
 * 读取 HTTP 服务配置。
 */
export function readGatewayHttpConfig(
    env: Environment = process.env,
): GatewayHttpConfig {

    return Object.freeze({

        host: optionalString(
            env,
            "GATEWAY_HOST",
            "127.0.0.1",
        ),

        port: integerValue(
            env,
            "GATEWAY_PORT",
            3000,
            1,
            65535,
        ),
    });
}


/**
 * 读取单个 Fabric 签名身份配置。
 */
export function readFabricIdentityConfig(
    env: Environment = process.env,
): FabricIdentityConfig {

    const mspId = mspIdValue(env);

    return Object.freeze({

        msp_id: mspId,

        identity_dir: pathValue(
            env,
            "FABRIC_IDENTITY_DIR",
        ),

        actor_id: actorIdValue(env),

        role: roleValue(env, mspId),
    });
}


/**
 * 读取 Fabric Gateway 超时配置。
 *
 * 提交交易与等待提交结果是两个不同阶段。
 */
export function readFabricTimeoutConfig(
    env: Environment = process.env,
): FabricTimeoutConfig {

    return Object.freeze({

        connect_ms: integerValue(
            env,
            "FABRIC_CONNECT_TIMEOUT_MS",
            5000,
            100,
            120000,
        ),

        evaluate_ms: integerValue(
            env,
            "FABRIC_EVALUATE_TIMEOUT_MS",
            5000,
            100,
            120000,
        ),

        endorse_ms: integerValue(
            env,
            "FABRIC_ENDORSE_TIMEOUT_MS",
            15000,
            100,
            120000,
        ),

        submit_ms: integerValue(
            env,
            "FABRIC_SUBMIT_TIMEOUT_MS",
            5000,
            100,
            120000,
        ),

        commit_status_ms: integerValue(
            env,
            "FABRIC_COMMIT_STATUS_TIMEOUT_MS",
            60000,
            100,
            300000,
        ),
    });
}


/**
 * 读取完整 Fabric 连接配置。
 *
 * 仅在签名实例启动时调用。
 */
export function readFabricConnectionConfig(
    env: Environment = process.env,
): FabricConnectionConfig {

    return Object.freeze({

        channel_name: requiredString(
            env,
            "FABRIC_CHANNEL",
        ),

        chaincode_name: requiredString(
            env,
            "FABRIC_CHAINCODE",
        ),

        contract_name: optionalString(
            env,
            "FABRIC_CONTRACT",
            "TrustAgentContract",
        ),

        peer_endpoint: peerEndpointValue(env),

        peer_host_alias: peerHostAliasValue(env),

        tls_cert_path: pathValue(
            env,
            "FABRIC_TLS_CERT_PATH",
        ),

        identity: readFabricIdentityConfig(env),

        timeouts: readFabricTimeoutConfig(env),
    });
}