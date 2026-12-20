import { GatewayHttpError } from "../http/errors";

import {
    requireBusinessId,
    requirePositiveInteger,
    requirePointAmount,
    requireSha256,
} from "./identifiers";

import {
    requireBusinessObject,
    requireBusinessArray,
    requireBusinessText,
} from "./validation";

import {
    normalizeOrderResponse,
} from "./order-response";


function invalidResponse(): never {
    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


function adapt<T>(action: () => T): T {

    try {
        return action();
    } catch (cause) {
        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
            null,
            cause,
        );
    }
}


function requireTransactionId(
    value: unknown,
): string {

    if (
        typeof value !== "string" ||
        !/^[a-f0-9]{64}$/.test(value)
    ) {
        return invalidResponse();
    }

    return value;
}


function requireKnownMsp(
    value: unknown,
    allowed: readonly string[],
): string {

    if (
        typeof value !== "string" ||
        !allowed.includes(value)
    ) {

        return invalidResponse();
    }

    return value;
}


function assertMatchingFields(
    object: Record<string, unknown>,
    expected: Readonly<Record<string, unknown>>,
): void {

    for (const [field, value] of Object.entries(expected)) {

        if (object[field] !== value) {
            return invalidResponse();
        }
    }
}


/**
 * 钱包查询结果。
 *
 * 不补造缺失余额，不自行计算实际余额。
 */
export function normalizeWalletResponse(
    walletId: string,
    response: unknown,
) {

    return adapt(() => {

        const object =
            requireBusinessObject(response);

        assertMatchingFields(object, {
            wallet_id: walletId,
        });

        const result: Record<string, unknown> = {

            wallet_id: walletId,

            available_balance: requirePointAmount(
                object.available_balance,
            ),

            frozen_balance: requirePointAmount(
                object.frozen_balance,
            ),
        };

        if (Object.hasOwn(object, "owner_msp")) {

            result.owner_msp =
                requireKnownMsp(
                    object.owner_msp,
                    [
                        "Org1MSP",
                        "Org2MSP",
                        "Org3MSP",
                        "Org4MSP",
                    ],
                );
        }

        for (const field of [
            "owner_id",
            "owner_type",
            "org_id",
            "user_id",
            "updated_at",
        ]) {

            if (Object.hasOwn(object, field)) {
                result[field] =
                    requireBusinessText(object[field]);
            }
        }

        return Object.freeze(result);
    });
}


/**
 * 根据任务查询当前订单。
 *
 * 只有真实订单记录才能作为成功结果。
 * 不生成 no_valid_order=true。
 */
export function normalizeTaskOrderResponse(
    taskId: string,
    response: unknown,
) {

    return adapt(() => {

        const object =
            requireBusinessObject(response);

        assertMatchingFields(object, {
            task_id: taskId,
        });

        return normalizeOrderResponse(
            requireBusinessId(object.order_id),
            object,
        );
    });
}


export interface EvidenceLookup {

    readonly order_id: string;

    readonly artifact_id: string;

    readonly version: number;
}


export function normalizeEvidenceLookupResponse(
    query: EvidenceLookup,
    response: unknown,
) {

    return adapt(() => {

        const object =
            requireBusinessObject(response);

        assertMatchingFields(object, {
            ...query,
        });

        const result: Record<string, unknown> = {

            ...query,

            round: requirePositiveInteger(
                object.round,
            ),

            subtask_id: requireBusinessId(
                object.subtask_id,
            ),

            agent_id: requireBusinessId(
                object.agent_id,
            ),

            sha256: requireSha256(
                object.sha256,
            ),

            kind: requireBusinessText(
                object.kind,
            ),

            tx_id: requireTransactionId(
                object.tx_id,
            ),
        };

        if (Object.hasOwn(object, "submitter_msp")) {

            result.submitter_msp =
                requireKnownMsp(
                    object.submitter_msp,
                    ["Org2MSP", "Org3MSP"],
                );
        }

        for (const field of [
            "org_id",
            "created_at",
        ]) {

            if (Object.hasOwn(object, field)) {
                result[field] =
                    requireBusinessText(object[field]);
            }
        }

        return Object.freeze(result);
    });
}


export interface FailureLookup {

    readonly order_id: string;

    readonly round: number;

    readonly subtask_id: string;

    readonly attempt: number;
}


export function normalizeFailureLookupResponse(
    query: FailureLookup,
    response: unknown,
) {

    return adapt(() => {

        const object =
            requireBusinessObject(response);

        assertMatchingFields(object, {
            ...query,
        });

        const result: Record<string, unknown> = {

            ...query,

            execution_id: requireBusinessId(
                object.execution_id,
            ),

            error_code: requireBusinessText(
                object.error_code,
            ),

            tx_id: requireTransactionId(
                object.tx_id,
            ),
        };

        if (Object.hasOwn(object, "submitter_msp")) {

            result.submitter_msp =
                requireKnownMsp(
                    object.submitter_msp,
                    ["Org2MSP", "Org3MSP"],
                );
        }

        for (const field of [
            "org_id",
            "agent_id",
            "created_at",
        ]) {

            if (Object.hasOwn(object, field)) {
                result[field] =
                    requireBusinessText(object[field]);
            }
        }

        return Object.freeze(result);
    });
}


/**
 * 订单历史分页结果。
 *
 * 保留链码返回的记录顺序及全部动作，
 * 不将历史记录自行解释为资金状态。
 */
export function normalizeOrderHistoryResponse(
    response: unknown,
    limit: number,
) {

    return adapt(() => {

        const object =
            requireBusinessObject(response);

        const source =
            requireBusinessArray(object.items);

        if (source.length > limit) {
            return invalidResponse();
        }

        const items = source.map(value => {

            const item =
                requireBusinessObject(value);

            const result: Record<string, unknown> = {

                tx_id: requireTransactionId(
                    item.tx_id,
                ),
            };

            if (Object.hasOwn(item, "actions")) {

                result.actions =
                    requireBusinessArray(
                        item.actions,
                    ).map(action => {

                        if (typeof action === "string") {
                            return requireBusinessText(
                                action,
                            );
                        }

                        const entry =
                            requireBusinessObject(
                                action,
                            );

                        return Object.freeze({
                            ...entry,
                        });
                    });
            }

            for (const field of [
                "order_id",
                "operation",
                "status",
                "actor_id",
                "created_at",
                "timestamp",
            ]) {

                if (Object.hasOwn(item, field)) {

                    result[field] =
                        requireBusinessText(
                            item[field],
                        );
                }
            }

            return Object.freeze(result);
        });

        const cursor = object.next_cursor;

        if (cursor !== null) {
            requireBusinessText(cursor);
        }

        return Object.freeze({

            items: Object.freeze(items),

            next_cursor: cursor,
        });
    });
}