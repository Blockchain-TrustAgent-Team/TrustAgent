import type {
    GatewayPrincipal,
} from "../auth/principal";

import type {
    CreateOrderRequest,
    OrderPlanItem,
} from "../types/business";

import {
    GatewayHttpError,
} from "../http/errors";

import {
    normalizeCreateOrderRequest,
} from "./normalize";

import {
    requireBusinessId,
} from "./identifiers";

import {
    invalidBusinessArgument,
    requireExactFields,
    requireUniqueStrings,
} from "./validation";


/**
 * 检查订单金额。
 *
 * 不重新报价，不修改请求金额。
 */
export function assertOrderAmounts(
    items: readonly OrderPlanItem[],
    totalAmount: number,
): void {

    let sum = 0;

    for (const item of items) {

        if (
            !Number.isSafeInteger(item.price) ||
            item.price < 0 ||
            Object.is(item.price, -0)
        ) {

            return invalidBusinessArgument();
        }

        sum += item.price;

        if (!Number.isSafeInteger(sum)) {

            return invalidBusinessArgument();
        }
    }

    if (sum !== totalAmount) {

        return invalidBusinessArgument();
    }
}


/**
 * 校验子任务及依赖关系。
 *
 * 使用拓扑排序检查循环依赖，
 * 不改变原始计划的子任务顺序。
 */
export function assertOrderDependencies(
    items: readonly OrderPlanItem[],
): void {

    if (items.length === 0) {

        return invalidBusinessArgument();
    }

    const ids = requireUniqueStrings(
        items.map(item => item.subtask_id),
    );

    const knownIds = new Set(ids);

    const inDegree = new Map<string, number>();

    const dependents = new Map<string, string[]>();

    for (const id of ids) {

        inDegree.set(id, 0);

        dependents.set(id, []);
    }

    for (const item of items) {

        requireUniqueStrings(item.dependencies);

        for (const dependency of item.dependencies) {

            if (
                dependency === item.subtask_id ||
                !knownIds.has(dependency)
            ) {

                return invalidBusinessArgument();
            }

            inDegree.set(
                item.subtask_id,
                inDegree.get(item.subtask_id)! + 1,
            );

            dependents.get(dependency)!.push(
                item.subtask_id,
            );
        }
    }

    const queue = ids.filter(
        id => inDegree.get(id) === 0,
    );

    let processed = 0;

    for (
        let index = 0;
        index < queue.length;
        index++
    ) {

        const id = queue[index];

        processed++;

        for (const dependent of dependents.get(id)!) {

            const remaining =
                inDegree.get(dependent)! - 1;

            inDegree.set(
                dependent,
                remaining,
            );

            if (remaining === 0) {

                queue.push(dependent);
            }
        }
    }

    if (processed !== items.length) {

        return invalidBusinessArgument();
    }
}


/**
 * 当前业务场景仅允许 Org2 和 Org3
 * 提供订单中的付费执行服务。
 */
export function assertOrderOrganizations(
    items: readonly OrderPlanItem[],
): void {

    for (const item of items) {

        if (
            item.org_id !== "ORG-002" &&
            item.org_id !== "ORG-003"
        ) {

            return invalidBusinessArgument();
        }
    }
}


/**
 * 创建订单并托管积分的请求校验。
 */
export function normalizeEscrowRequest(
    value: unknown,
    principal: GatewayPrincipal,
): CreateOrderRequest {

    if (principal.role !== "CLIENT") {

        throw new GatewayHttpError(
            "FORBIDDEN",
        );
    }

    const request =
        normalizeCreateOrderRequest(value);

    assertOrderAmounts(
        request.items,
        request.total_amount,
    );

    assertOrderDependencies(
        request.items,
    );

    assertOrderOrganizations(
        request.items,
    );

    return request;
}


/**
 * 订单查询参数校验。
 */
export function normalizeGetOrderRequest(
    value: unknown,
): Readonly<{ order_id: string }> {

    const object = requireExactFields(
        value,
        ["order_id"],
    );

    return Object.freeze({

        order_id: requireBusinessId(
            object.order_id,
        ),
    });
}