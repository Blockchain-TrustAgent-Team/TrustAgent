/**
 * Fabric 网络连接及业务身份公共类型。
 */

export type FabricMspId =
    | "Org1MSP"
    | "Org2MSP"
    | "Org3MSP"
    | "Org4MSP";

export type FabricRole =
    | "CLIENT"
    | "PLATFORM_SERVICE"
    | "PROVIDER"
    | "ORG_SERVICE"
    | "AI_REVIEWER"
    | "SUPERVISOR"
    | "INITIALIZER";

/**
 * 单个签名实例的身份配置。
 *
 * 每个签名实例只加载一个业务身份，
 * 不允许根据 HTTP 请求任意切换私钥。
 */
export interface FabricIdentityConfig {
    readonly msp_id: FabricMspId;
    readonly identity_dir: string;
    readonly actor_id: string;
    readonly role: FabricRole;
}

/**
 * Fabric Gateway SDK 各阶段的超时配置。
 * 单位：毫秒。
 */
export interface FabricTimeoutConfig {
    readonly connect_ms: number;
    readonly evaluate_ms: number;
    readonly endorse_ms: number;
    readonly submit_ms: number;
    readonly commit_status_ms: number;
}

/**
 * Fabric 网络连接配置。
 */
export interface FabricConnectionConfig {
    readonly channel_name: string;
    readonly chaincode_name: string;
    readonly contract_name: string;

    readonly peer_endpoint: string;
    readonly peer_host_alias: string;
    readonly tls_cert_path: string;

    readonly identity: FabricIdentityConfig;
    readonly timeouts: FabricTimeoutConfig;
}

/**
 * 不包含私钥及证书内容的身份信息。
 */
export interface FabricPrincipal {
    readonly actor_id: string;
    readonly msp_id: FabricMspId;
    readonly role: FabricRole;
}

/**
 * MSP 与业务角色的合法对应关系。
 *
 * 此处仅用于配置层校验，
 * 实际身份仍需通过证书属性验证。
 */
export const FABRIC_MSP_ROLES: Readonly<
    Record<FabricMspId, readonly FabricRole[]>
> = Object.freeze({
    Org1MSP: Object.freeze([
        "CLIENT",
        "PLATFORM_SERVICE",
    ] as const),

    Org2MSP: Object.freeze([
        "PROVIDER",
        "ORG_SERVICE",
    ] as const),

    Org3MSP: Object.freeze([
        "PROVIDER",
        "ORG_SERVICE",
    ] as const),

    Org4MSP: Object.freeze([
        "AI_REVIEWER",
        "SUPERVISOR",
        "INITIALIZER",
    ] as const),
});