/**
 * Fabric Gateway TLS/gRPC 连接管理。
 *
 * 每个连接绑定一个独立业务身份。
 * 不允许根据外部请求动态替换签名身份。
 */

import { readFile } from "node:fs/promises";

import { X509Certificate } from "node:crypto";

import * as grpc from "@grpc/grpc-js";

import {
    connect,
    hash,
    type Gateway,
    type Network,
    type Contract,
} from "@hyperledger/fabric-gateway";

import {
    type FabricConnectionConfig,
    type FabricPrincipal,
} from "../types/fabric";

import {
    loadFabricIdentity,
    type LoadedFabricIdentity,
} from "./identity";


/**
 * Fabric 连接建立及资源访问错误。
 */
export class FabricConnectionError extends Error {

    public constructor(message: string) {

        super(message);

        this.name = "FabricConnectionError";
    }
}


/**
 * 不包含证书原文、私钥及签名器的连接信息。
 */
export interface FabricConnectionInfo {

    readonly principal: FabricPrincipal;

    readonly peer_endpoint: string;

    readonly channel_name: string;

    readonly chaincode_name: string;

    readonly contract_name: string;

    readonly certificate_fingerprint: string;
}


/**
 * Fabric 连接运行时接口。
 *
 * 调用方可以获取绑定身份的 Network 和 Contract，
 * 但不能替换底层签名身份。
 */
export interface FabricConnection {

    readonly info: FabricConnectionInfo;

    readonly closed: boolean;

    getNetwork(): Network;

    getContract(): Contract;

    close(): void;
}


/**
 * 加载并检查 Peer TLS CA 证书。
 *
 * 实际 TLS 信任关系及主机名校验由 gRPC 完成。
 */
async function loadTlsCertificate(
    certificatePath: string,
): Promise<Buffer> {

    let certificatePem: Buffer;

    try {

        certificatePem = await readFile(
            certificatePath,
        );

    } catch {

        throw new FabricConnectionError(
            "无法读取 Peer TLS CA 证书",
        );
    }

    let certificate: X509Certificate;

    try {

        certificate = new X509Certificate(
            certificatePem,
        );

    } catch {

        throw new FabricConnectionError(
            "Peer TLS CA 证书格式无效",
        );
    }

    if (!certificate.ca) {

        throw new FabricConnectionError(
            "Peer TLS 信任证书必须为 CA 证书",
        );
    }

    const validFrom = Date.parse(
        certificate.validFrom,
    );

    const validTo = Date.parse(
        certificate.validTo,
    );

    const now = Date.now();

    if (
        !Number.isFinite(validFrom) ||
        !Number.isFinite(validTo) ||
        now < validFrom ||
        now >= validTo
    ) {

        throw new FabricConnectionError(
            "Peer TLS CA 证书不在有效期内",
        );
    }

    return certificatePem;
}


/**
 * 创建启用 TLS 的 gRPC Client。
 *
 * Windows 宿主机访问示例：
 *
 * endpoint: 127.0.0.1:7051
 * host alias: peer0.org1.trustagent
 *
 * 使用实际 Peer 证书主机名进行 TLS 校验，
 * 不关闭 TLS 证书验证。
 */
function createGrpcClient(
    config: FabricConnectionConfig,
    tlsCertificate: Buffer,
): grpc.Client {

    const credentials = grpc.credentials.createSsl(
        tlsCertificate,
    );

    return new grpc.Client(

        config.peer_endpoint,

        credentials,

        {
            "grpc.ssl_target_name_override":
                config.peer_host_alias,

            "grpc.default_authority":
                config.peer_host_alias,
        },
    );
}


/**
 * 等待 gRPC 通道进入 READY 状态。
 *
 * 此过程包含实际网络连接和 TLS 握手。
 */
async function waitForGrpcReady(
    client: grpc.Client,
    timeoutMs: number,
): Promise<void> {

    const deadline = Date.now() + timeoutMs;

    await new Promise<void>((resolve, reject) => {

        client.waitForReady(

            deadline,

            (error?: Error) => {

                if (error) {

                    reject(
                        new FabricConnectionError(
                            "Peer TLS/gRPC 连接失败或超时",
                        ),
                    );

                    return;
                }

                resolve();
            },
        );
    });
}


/**
 * 创建绑定独立身份的 Fabric Gateway。
 *
 * 各阶段使用独立请求截止时间，
 * 避免单个超时参数影响全部交易流程。
 */
function createGateway(
    client: grpc.Client,
    identity: LoadedFabricIdentity,
    config: FabricConnectionConfig,
): Gateway {

    return connect({

        client,

        identity: identity.identity,

        signer: identity.signer,

        hash: hash.sha256,

        evaluateOptions: () => ({

            deadline:
                Date.now() +
                config.timeouts.evaluate_ms,
        }),

        endorseOptions: () => ({

            deadline:
                Date.now() +
                config.timeouts.endorse_ms,
        }),

        submitOptions: () => ({

            deadline:
                Date.now() +
                config.timeouts.submit_ms,
        }),

        commitStatusOptions: () => ({

            deadline:
                Date.now() +
                config.timeouts.commit_status_ms,
        }),
    });
}


/**
 * Fabric 连接资源管理实现。
 *
 * Gateway 与 gRPC Client 必须分别关闭。
 */
class ManagedFabricConnection
    implements FabricConnection {

    public readonly info: FabricConnectionInfo;

    private readonly client: grpc.Client;

    private readonly gateway: Gateway;

    private readonly network: Network;

    private readonly contract: Contract;

    private isClosed = false;


    public constructor(
        client: grpc.Client,
        gateway: Gateway,
        identity: LoadedFabricIdentity,
        config: FabricConnectionConfig,
    ) {

        this.client = client;

        this.gateway = gateway;

        this.network = gateway.getNetwork(
            config.channel_name,
        );

        this.contract = this.network.getContract(
            config.chaincode_name,
            config.contract_name,
        );

        this.info = Object.freeze({

            principal: identity.principal,

            peer_endpoint: config.peer_endpoint,

            channel_name: config.channel_name,

            chaincode_name: config.chaincode_name,

            contract_name: config.contract_name,

            certificate_fingerprint:
                identity.certificate_fingerprint,
        });
    }


    public get closed(): boolean {

        return this.isClosed;
    }


    /**
     * 禁止通过已关闭的连接获取新操作对象。
     */
    private assertOpen(): void {

        if (this.isClosed) {

            throw new FabricConnectionError(
                "Fabric 连接已经关闭",
            );
        }
    }


    public getNetwork(): Network {

        this.assertOpen();

        return this.network;
    }


    public getContract(): Contract {

        this.assertOpen();

        return this.contract;
    }


    /**
     * 允许重复调用 close()。
     *
     * 即使 Gateway 关闭失败，
     * 也必须尝试释放底层 gRPC Client。
     */
    public close(): void {

        if (this.isClosed) {
            return;
        }

        this.isClosed = true;

        try {

            this.gateway.close();

        } finally {

            this.client.close();
        }
    }
}


/**
 * 建立单个独立身份的 Fabric 连接。
 *
 * 执行顺序：
 *
 * 1. 加载并校验业务身份；
 * 2. 加载 Peer TLS CA 证书；
 * 3. 创建 TLS gRPC Client；
 * 4. 等待真实 TLS/gRPC 连接就绪；
 * 5. 创建 Fabric Gateway；
 * 6. 获取 Network 和 Contract。
 *
 * 任何步骤失败时释放已创建的网络资源。
 */
export async function openFabricConnection(
    config: FabricConnectionConfig,
): Promise<FabricConnection> {

    const identity = await loadFabricIdentity(
        config.identity,
    );

    const tlsCertificate = await loadTlsCertificate(
        config.tls_cert_path,
    );

    let client: grpc.Client | undefined;

    let gateway: Gateway | undefined;

    try {

        client = createGrpcClient(
            config,
            tlsCertificate,
        );

        await waitForGrpcReady(
            client,
            config.timeouts.connect_ms,
        );

        gateway = createGateway(
            client,
            identity,
            config,
        );

        return new ManagedFabricConnection(

            client,

            gateway,

            identity,

            config,
        );

    } catch (error) {

        try {

            gateway?.close();

        } catch {

            // 清理异常不覆盖原始连接错误。
        }

        try {

            client?.close();

        } catch {

            // 尽力释放底层网络资源。
        }

        if (error instanceof FabricConnectionError) {

            throw error;
        }

        throw new FabricConnectionError(
            "无法初始化 Fabric Gateway 连接",
        );
    }
}