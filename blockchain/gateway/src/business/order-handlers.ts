import type {
    GatewayPrincipal,
} from "../auth/principal";

import {
    GatewayHttpError,
} from "../http/errors";

import {
    normalizeEscrowRequest,
    normalizeGetOrderRequest,
} from "./orders";

import {
    normalizeOrderResponse,
} from "./order-response";

import {
    executeBusinessWrite,
    type BusinessSubmitExecutor,
} from "./execution";


export type OrderQueryExecutor = (

    operation: "GetOrder",

    payload: Readonly<Record<string, unknown>>,

) => Promise<unknown>;


/**
 * 创建订单并托管积分。
 *
 * 不直接修改余额，
 * 不自动重试资金交易。
 */
export async function handleCreateOrder(

    principal: GatewayPrincipal,

    value: unknown,

    submit: BusinessSubmitExecutor,

) {

    const request =
        normalizeEscrowRequest(
            value,
            principal,
        );

    return executeBusinessWrite(

        "CreateOrderAndEscrow",

        { ...request },

        submit,
    );
}


/**
 * 查询订单。
 *
 * 链码负责最终访问权限校验。
 * Gateway 对买方身份额外检查订单归属。
 */
export async function handleGetOrder(

    principal: GatewayPrincipal,

    value: unknown,

    evaluate: OrderQueryExecutor,

) {

    const request =
        normalizeGetOrderRequest(value);

    const response = await evaluate(

        "GetOrder",

        { ...request },
    );

    const result =
        normalizeOrderResponse(
            request.order_id,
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

        if (
            !items.some(
                item => item.org_id === principal.org_id,
            )
        ) {

            throw new GatewayHttpError(
                "FORBIDDEN",
            );
        }
    }

    return result;
}