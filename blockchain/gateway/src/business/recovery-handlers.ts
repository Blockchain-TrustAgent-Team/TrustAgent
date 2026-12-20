import type {
    GatewayPrincipal,
} from "../auth/principal";

import {
    GatewayHttpError,
} from "../http/errors";

import {
    requireBusinessId,
    requirePositiveInteger,
} from "./identifiers";

import {
    requireExactFields,
    requireBusinessText,
    invalidBusinessArgument,
} from "./validation";

import {
    normalizeWalletResponse,
    normalizeTaskOrderResponse,
    normalizeEvidenceLookupResponse,
    normalizeFailureLookupResponse,
    normalizeOrderHistoryResponse,
} from "./recovery-response";


export type RecoveryQueryOperation =
    | "GetWallet"
    | "GetOrderHistory"
    | "GetOrderByTask"
    | "GetEvidence"
    | "GetFailure";


export type RecoveryQueryExecutor = (

    operation: RecoveryQueryOperation,

    payload: Readonly<Record<string, unknown>>,

) => Promise<unknown>;


/**
 * 钱包访问权限预检查。
 *
 * 最终权限仍由链码检查。
 */
export function assertWalletAccess(
    principal: GatewayPrincipal,
    walletId: string,
): void {

    switch (principal.role) {

        case "CLIENT":

            if (walletId === principal.actor_id) {
                return;
            }

            break;

        case "PROVIDER":

            if (walletId === principal.org_id) {
                return;
            }

            break;

        case "PLATFORM_SERVICE":
        case "SUPERVISOR":

            return;
    }

    throw new GatewayHttpError("FORBIDDEN");
}


export async function handleGetWallet(
    principal: GatewayPrincipal,
    value: unknown,
    evaluate: RecoveryQueryExecutor,
) {

    const object = requireExactFields(
        value,
        ["wallet_id"],
    );

    const walletId =
        requireBusinessId(object.wallet_id);

    assertWalletAccess(
        principal,
        walletId,
    );

    const response = await evaluate(
        "GetWallet",
        { wallet_id: walletId },
    );

    return normalizeWalletResponse(
        walletId,
        response,
    );
}


export async function handleGetOrderByTask(
    principal: GatewayPrincipal,
    value: unknown,
    evaluate: RecoveryQueryExecutor,
) {

    const object = requireExactFields(
        value,
        ["task_id"],
    );

    const taskId =
        requireBusinessId(object.task_id);

    const response = await evaluate(
        "GetOrderByTask",
        { task_id: taskId },
    );

    const result =
        normalizeTaskOrderResponse(
            taskId,
            response,
        );

    if (
        principal.role === "CLIENT" &&
        result.user_id !== principal.actor_id
    ) {
        throw new GatewayHttpError(
            "FORBIDDEN",
        );
    }

    if (
        principal.role === "PROVIDER" ||
        principal.role === "ORG_SERVICE"
    ) {

        const items = result.items as readonly {
            org_id: string;
        }[];

        if (!items.some(
            item => item.org_id === principal.org_id,
        )) {
            throw new GatewayHttpError(
                "FORBIDDEN",
            );
        }
    }

    return result;
}


export async function handleGetEvidence(
    value: unknown,
    evaluate: RecoveryQueryExecutor,
) {

    const object = requireExactFields(
        value,
        [
            "order_id",
            "artifact_id",
            "version",
        ],
    );

    const query = {

        order_id: requireBusinessId(
            object.order_id,
        ),

        artifact_id: requireBusinessId(
            object.artifact_id,
        ),

        version: requirePositiveInteger(
            object.version,
        ),
    };

    const response = await evaluate(
        "GetEvidence",
        query,
    );

    return normalizeEvidenceLookupResponse(
        query,
        response,
    );
}


export async function handleGetFailure(
    value: unknown,
    evaluate: RecoveryQueryExecutor,
) {

    const object = requireExactFields(
        value,
        [
            "order_id",
            "round",
            "subtask_id",
            "attempt",
        ],
    );

    const query = {

        order_id: requireBusinessId(
            object.order_id,
        ),

        round: requirePositiveInteger(
            object.round,
        ),

        subtask_id: requireBusinessId(
            object.subtask_id,
        ),

        attempt: requirePositiveInteger(
            object.attempt,
        ),
    };

    if (
        query.round > 2 ||
        query.attempt > 2
    ) {
        return invalidBusinessArgument();
    }

    const response = await evaluate(
        "GetFailure",
        query,
    );

    return normalizeFailureLookupResponse(
        query,
        response,
    );
}


export async function handleGetOrderHistory(
    value: unknown,
    evaluate: RecoveryQueryExecutor,
) {

    const object = requireExactFields(
        value,
        ["order_id"],
        ["cursor", "limit"],
    );

    const limit =
        Object.hasOwn(object, "limit")
            ? requirePositiveInteger(
                object.limit,
            )
            : 50;

    if (limit > 100) {
        return invalidBusinessArgument();
    }

    const query = {

        order_id: requireBusinessId(
            object.order_id,
        ),

        limit,

        ...(
            Object.hasOwn(object, "cursor")
                ? {
                    cursor: requireBusinessText(
                        object.cursor,
                    ),
                }
                : {}
        ),
    };

    const response = await evaluate(
        "GetOrderHistory",
        query,
    );

    return normalizeOrderHistoryResponse(
        response,
        limit,
    );
}