/**
 * Gateway 业务操作权限控制。
 *
 * 这里只进行角色级操作授权。
 *
 * 订单归属、智能体归属、验收参与资格、
 * 资金状态及业务状态等对象级权限，
 * 必须由后续业务适配器和链码继续验证。
 */

import {
    EVALUATE_OPERATIONS,
    SUBMIT_OPERATIONS,
    type EvaluateOperation,
    type SubmitOperation,
} from "../fabric/contract";

import {
    findPrincipalByActor,
    type GatewayPrincipal,
    type RuntimeRole,
} from "./principal";


/**
 * Gateway 账本查询操作。
 *
 * 不属于 TrustAgent 业务链码函数。
 */
export const LEDGER_OPERATIONS = Object.freeze({

    GET_LEDGER_OVERVIEW:
        "GetLedgerOverview",

    GET_LEDGER_BLOCK:
        "GetLedgerBlock",

    GET_LEDGER_TRANSACTION:
        "GetLedgerTransaction",

} as const);


export type LedgerOperation =
    typeof LEDGER_OPERATIONS[
        keyof typeof LEDGER_OPERATIONS
    ];


export type GatewayOperation =
    | EvaluateOperation
    | SubmitOperation
    | LedgerOperation;


export class PermissionDeniedError
    extends Error {

    public readonly code = "FORBIDDEN";

    public readonly operation: string;

    public constructor(operation: string) {

        super("当前身份无权执行该操作");

        this.name = "PermissionDeniedError";

        this.operation = operation;
    }
}


const ALL_ROLES:
    readonly RuntimeRole[] = Object.freeze([

        "CLIENT",

        "PLATFORM_SERVICE",

        "PROVIDER",

        "ORG_SERVICE",

        "AI_REVIEWER",

        "SUPERVISOR",
    ]);


const ORDER_PARTICIPANT_ROLES:
    readonly RuntimeRole[] = ALL_ROLES;


const PERMISSIONS:
    Readonly<
        Record<
            GatewayOperation,
            readonly RuntimeRole[]
        >
    > = Object.freeze({

    // =========================
    // Internal identity query
    // =========================

    [EVALUATE_OPERATIONS.GET_CALLER_MSP]:
        ALL_ROLES,


    // =========================
    // Agent registry
    // =========================

    [SUBMIT_OPERATIONS.REGISTER_AGENT]:
        ["PROVIDER"],

    [SUBMIT_OPERATIONS.RETIRE_AGENT]: ["PROVIDER"],

    [SUBMIT_OPERATIONS.UPDATE_AGENT_PRICE]:
        ["PROVIDER"],

    [EVALUATE_OPERATIONS.GET_AGENT]:
        ALL_ROLES,


    // =========================
    // Order and escrow
    // =========================

    [SUBMIT_OPERATIONS.CREATE_ORDER_AND_ESCROW]:
        ["CLIENT"],

    [EVALUATE_OPERATIONS.GET_ORDER]:
        ORDER_PARTICIPANT_ROLES,

    [EVALUATE_OPERATIONS.GET_ORDER_HISTORY]:
        ORDER_PARTICIPANT_ROLES,

    [EVALUATE_OPERATIONS.GET_ORDER_BY_TASK]:
        ORDER_PARTICIPANT_ROLES,


    // =========================
    // Evidence and execution
    // =========================

    [SUBMIT_OPERATIONS.SUBMIT_EVIDENCE]:
        ["ORG_SERVICE"],

    [SUBMIT_OPERATIONS.RECORD_FAILURE]:
        ["ORG_SERVICE"],

    [EVALUATE_OPERATIONS.GET_EVIDENCE]:
        ORDER_PARTICIPANT_ROLES,

    [EVALUATE_OPERATIONS.GET_FAILURE]:
        ORDER_PARTICIPANT_ROLES,

    [EVALUATE_OPERATIONS.VERIFY_EVIDENCE]:
        ORDER_PARTICIPANT_ROLES,


    // =========================
    // Review
    // =========================

    [SUBMIT_OPERATIONS.START_REVIEW]:
        ["PLATFORM_SERVICE"],

    [SUBMIT_OPERATIONS.SUBMIT_VOTE]:
        [
            "CLIENT",
            "AI_REVIEWER",
            "SUPERVISOR",
        ],

    [EVALUATE_OPERATIONS.GET_REVIEW]:
        ORDER_PARTICIPANT_ROLES,


    // =========================
    // Wallet and settlement
    // =========================

    [EVALUATE_OPERATIONS.GET_WALLET]:
        [
            "CLIENT",
            "PROVIDER",
            "PLATFORM_SERVICE",
            "SUPERVISOR",
        ],

    [EVALUATE_OPERATIONS.GET_SETTLEMENT]:
        ORDER_PARTICIPANT_ROLES,


    // =========================
    // Idempotency receipt
    // =========================

    [EVALUATE_OPERATIONS.GET_REQUEST_RECEIPT]:
        ALL_ROLES,


    // =========================
    // Ledger explorer
    // =========================

    [LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW]:
        ALL_ROLES,

    [LEDGER_OPERATIONS.GET_LEDGER_BLOCK]:
        ALL_ROLES,

    [LEDGER_OPERATIONS.GET_LEDGER_TRANSACTION]:
        ALL_ROLES,
});


/**
 * 检查主体是否与服务端运行时身份目录一致。
 *
 * 防止伪造角色、MSP、组织或签名实例映射。
 *
 * 注意：
 * 此检查不能代替 Token 认证。
 */
function isKnownPrincipal(
    principal: GatewayPrincipal,
): boolean {

    if (
        typeof principal !== "object" ||
        principal === null
    ) {

        return false;
    }

    const expected =
        findPrincipalByActor(
            principal.actor_id,
        );

    if (!expected) {

        return false;
    }

    return (

        expected.role === principal.role &&

        expected.msp_id === principal.msp_id &&

        expected.org_id === principal.org_id &&

        expected.signer_id === principal.signer_id
    );
}


/**
 * 判断认证主体是否拥有指定操作的角色级权限。
 *
 * 未知操作默认拒绝。
 */
export function canExecuteOperation(
    principal: GatewayPrincipal,
    operation: string,
): boolean {

    if (!isKnownPrincipal(principal)) {

        return false;
    }

    if (
        !Object.prototype.hasOwnProperty.call(

            PERMISSIONS,

            operation,
        )
    ) {

        return false;
    }

    const allowedRoles = PERMISSIONS[
        operation as GatewayOperation
    ];

    return allowedRoles.includes(
        principal.role,
    );
}


/**
 * 强制执行操作权限检查。
 */
export function assertOperationAllowed(
    principal: GatewayPrincipal,
    operation: string,
): asserts operation is GatewayOperation {

    if (
        !canExecuteOperation(
            principal,
            operation,
        )
    ) {

        throw new PermissionDeniedError(
            operation,
        );
    }
}