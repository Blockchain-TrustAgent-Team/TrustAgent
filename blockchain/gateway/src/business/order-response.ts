import {
    GatewayHttpError,
} from "../http/errors";

import {
    ORDER_STATUS,
    REFUND_REASON,
} from "../types/business";

import {
    requireBusinessId,
    requirePositiveInteger,
    requirePointAmount,
    requireSha256,
    requireSha256Array,
    requireBusinessIdArray,
} from "./identifiers";

import {
    requireBusinessObject,
    requireBusinessArray,
    requireBusinessText,
} from "./validation";

import {
    assertOrderAmounts,
    assertOrderDependencies,
    assertOrderOrganizations,
} from "./orders";

import {
    computePlanHash,
    projectOrderPlanItem,
} from "./hashes";


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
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


/**
 * 校验并投影订单查询结果。
 *
 * 不直接转发未知链码内部字段。
 */
export function normalizeOrderResponse(
    expectedOrderId: string,
    response: unknown,
): Readonly<Record<string, unknown>> {

    try {

        const object =
            requireBusinessObject(response);

        const orderId =
            requireBusinessId(object.order_id);

        if (orderId !== expectedOrderId) {

            return invalidResponse();
        }

        const status =
            requireBusinessText(object.status);

        if (
            !Object.values(ORDER_STATUS).some(
                value => value === status,
            )
        ) {

            return invalidResponse();
        }

        const items = Object.freeze(

            requireBusinessArray(
                object.items,
            ).map(projectOrderPlanItem),
        );

        const totalAmount =
            requirePointAmount(
                object.total_amount,
            );

        const escrowAmount =
            requirePointAmount(
                object.escrow_amount,
            );

        assertOrderAmounts(
            items,
            totalAmount,
        );

        assertOrderDependencies(items);

        assertOrderOrganizations(items);

        const result: Record<string, unknown> = {

            order_id: orderId,

            task_id: requireBusinessId(
                object.task_id,
            ),

            task_revision: requirePositiveInteger(
                object.task_revision,
            ),

            user_id: requireBusinessId(
                object.user_id,
            ),

            plan_id: requireBusinessId(
                object.plan_id,
            ),

            requirements_hash: requireSha256(
                object.requirements_hash,
            ),

            plan_hash: requireSha256(
                object.plan_hash,
            ),

            input_hashes: requireSha256Array(
                object.input_hashes,
            ),

            items,

            total_amount: totalAmount,

            escrow_amount: escrowAmount,

            escrow_tx_id: requireTransactionId(
                object.escrow_tx_id,
            ),

            status,
        };

        if (
            computePlanHash(result) !==
            result.plan_hash
        ) {

            return invalidResponse();
        }

        if (Object.hasOwn(object, "current_round")) {

            result.current_round =
                requirePositiveInteger(
                    object.current_round,
                );
        }

        if (Object.hasOwn(object, "redo_subtask_ids")) {

            result.redo_subtask_ids =
                requireBusinessIdArray(
                    object.redo_subtask_ids,
                );
        }

        if (Object.hasOwn(object, "refund_reason")) {

            const reason = object.refund_reason;

            if (
                !Object.values(REFUND_REASON).some(
                    value => value === reason,
                )
            ) {

                return invalidResponse();
            }

            result.refund_reason = reason;
        }

        for (const field of [

            "refund_tx_id",

            "settlement_tx_id",

        ]) {

            if (Object.hasOwn(object, field)) {

                result[field] =
                    requireTransactionId(
                        object[field],
                    );
            }
        }

        return Object.freeze(result);

    } catch (cause) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
            null,
            cause,
        );
    }
}