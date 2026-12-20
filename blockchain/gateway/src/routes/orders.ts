import type {
    GatewayRouter,
} from "../http/router";

import {
    GatewayHttpError,
} from "../http/errors";

import {
    sendSuccess,
} from "../http/response";

import {
    sendBusinessTransactionResponse,
} from "../http/business-response";

import {
    handleCreateOrder,
    handleGetOrder,
} from "../business/order-handlers";

import {
    requireBusinessId,
} from "../business/identifiers";


function rejectUnexpectedQuery(
    query: URLSearchParams,
): void {

    if ([...query.keys()].length > 0) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }
}


export function registerOrderRoutes(
    router: GatewayRouter,
): void {

    router.register({

        method: "POST",

        path: "/api/v1/orders",

        operation: "CreateOrderAndEscrow",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const body =
                await context.readBody();

            const result =
                await handleCreateOrder(

                    context.principal,

                    body,

                    (operation, payload) =>
                        context.submit(
                            operation,
                            payload,
                        ),
                );

            sendBusinessTransactionResponse(

                response,

                context.request_id,

                result,
            );
        },
    });


    router.register({

        method: "GET",

        path: "/api/v1/orders/:order_id",

        operation: "GetOrder",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const orderId =
                requireBusinessId(
                    context.params.order_id,
                );

            const result =
                await handleGetOrder(

                    context.principal,

                    {
                        order_id: orderId,
                    },

                    (operation, payload) =>
                        context.evaluate(
                            operation,
                            payload,
                        ),
                );

            sendSuccess(

                response,

                context.request_id,

                result,

                200,
            );
        },
    });
}