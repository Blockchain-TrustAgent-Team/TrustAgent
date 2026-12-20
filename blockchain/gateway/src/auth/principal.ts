/**
 * Gateway 认证主体及运行时身份定义。
 *
 * 身份由服务端可信配置确定，
 * 不接受 HTTP 请求自行声明角色或 MSP。
 */

import type {
    FabricMspId,
    FabricRole,
    FabricPrincipal,
} from "../types/fabric";


export type RuntimeRole = Exclude<
    FabricRole,
    "INITIALIZER"
>;


export interface GatewayPrincipal
    extends FabricPrincipal {

    readonly role: RuntimeRole;

    readonly signer_id: string;

    readonly org_id: string;
}


function createPrincipal(
    actorId: string,
    mspId: FabricMspId,
    role: RuntimeRole,
    signerId: string,
    orgId: string,
): GatewayPrincipal {

    return Object.freeze({

        actor_id: actorId,

        msp_id: mspId,

        role,

        signer_id: signerId,

        org_id: orgId,
    });
}


/**
 * 当前 TrustAgent 演示环境的运行时身份目录。
 *
 * INITIALIZER 不属于运行时身份，
 * 不允许通过 Gateway HTTP 接口调用。
 */
export const RUNTIME_PRINCIPALS:
    readonly GatewayPrincipal[] = Object.freeze([

    createPrincipal(
        "USR-001",
        "Org1MSP",
        "CLIENT",
        "buyer1",
        "ORG-001",
    ),

    createPrincipal(
        "USR-002",
        "Org1MSP",
        "CLIENT",
        "buyer2",
        "ORG-001",
    ),

    createPrincipal(
        "SVC-PLATFORM",
        "Org1MSP",
        "PLATFORM_SERVICE",
        "platform-service",
        "ORG-001",
    ),

    createPrincipal(
        "USR-003",
        "Org2MSP",
        "PROVIDER",
        "provider2",
        "ORG-002",
    ),

    createPrincipal(
        "SVC-ORG2",
        "Org2MSP",
        "ORG_SERVICE",
        "org2-service",
        "ORG-002",
    ),

    createPrincipal(
        "USR-004",
        "Org3MSP",
        "PROVIDER",
        "provider3",
        "ORG-003",
    ),

    createPrincipal(
        "SVC-ORG3",
        "Org3MSP",
        "ORG_SERVICE",
        "org3-service",
        "ORG-003",
    ),

    createPrincipal(
        "SVC-AI-REVIEWER",
        "Org4MSP",
        "AI_REVIEWER",
        "ai-reviewer",
        "ORG-004",
    ),

    createPrincipal(
        "USR-005",
        "Org4MSP",
        "SUPERVISOR",
        "supervisor",
        "ORG-004",
    ),
]);


const principalsByActor =
    new Map<string, GatewayPrincipal>(

        RUNTIME_PRINCIPALS.map(

            principal => [

                principal.actor_id,

                principal,
            ],
        ),
    );


const principalsBySigner =
    new Map<string, GatewayPrincipal>(

        RUNTIME_PRINCIPALS.map(

            principal => [

                principal.signer_id,

                principal,
            ],
        ),
    );


/**
 * 根据可信 Actor ID 获取运行时身份。
 */
export function findPrincipalByActor(
    actorId: string,
): GatewayPrincipal | undefined {

    return principalsByActor.get(actorId);
}


/**
 * 根据可信签名实例 ID 获取运行时身份。
 */
export function findPrincipalBySigner(
    signerId: string,
): GatewayPrincipal | undefined {

    return principalsBySigner.get(signerId);
}


/**
 * 检查认证主体是否与实际签名证书身份一致。
 *
 * 用于独立签名实例的启动检查及请求处理。
 */
export function matchesFabricPrincipal(
    expected: GatewayPrincipal,
    actual: FabricPrincipal,
): boolean {

    return (

        expected.actor_id === actual.actor_id &&

        expected.msp_id === actual.msp_id &&

        expected.role === actual.role
    );
}