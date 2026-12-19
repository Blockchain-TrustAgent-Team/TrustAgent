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
    parsePositiveBusinessInteger,
} from "../business/identifiers";

import {
    handleGetWallet,
    handleGetOrderByTask,
    handleGetEvidence,
    handleGetFailure,
    handleGetOrderHistory,
} from "../business/recovery-handlers";


function rejectUnexpectedQuery(
    query: URLSearchParams,
): void {

    if ([...query.keys()].length > 0) {
        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }
}


function parseHistoryQuery(
    query: URLSearchParams,
): Record<string, unknown> {

    const result: Record<string, unknown> = {};

    for (const key of query.keys()) {

        if (
            (key !== "cursor" && key !== "limit") ||
            query.getAll(key).length !== 1
        ) {
            throw new GatewayHttpError(
                "INVALID_ARGUMENT",
            );
        }

        const value = query.get(key)!;

        result[key] =
            key === "limit"
                ? parsePositiveBusinessInteger(value)
                : value;
    }

    return result;
}


export function registerRecoveryRoutes(
    router: GatewayRouter,
): void {

    router.register({

        method: "GET",

        path: "/api/v1/wallets/:wallet_id",

        operation: "GetWallet",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result = await handleGetWallet(
                context.principal,
                {
                    wallet_id:
                        context.params.wallet_id,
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


    router.register({

        method: "GET",

        path: "/api/v1/orders/:order_id/history",

        operation: "GetOrderHistory",

        async handler(context, response) {

            const result =
                await handleGetOrderHistory(
                    {
                        order_id:
                            context.params.order_id,

                        ...parseHistoryQuery(
                            context.parsed.query,
                        ),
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


    router.register({

        method: "GET",

        path: "/api/v1/tasks/:task_id/order",

        operation: "GetOrderByTask",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result =
                await handleGetOrderByTask(
                    context.principal,
                    {
                        task_id:
                            context.params.task_id,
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


    router.register({

        method: "GET",

        path: "/api/v1/orders/:order_id/evidence/:artifact_id/:version",

        operation: "GetEvidence",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result =
                await handleGetEvidence(
                    {
                        order_id:
                            context.params.order_id,

                        artifact_id:
                            context.params.artifact_id,

                        version:
                            parsePositiveBusinessInteger(
                                context.params.version,
                            ),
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


    router.register({

        method: "GET",

        path: "/api/v1/orders/:order_id/failures/:round/:subtask_id/:attempt",

        operation: "GetFailure",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result =
                await handleGetFailure(
                    {
                        order_id:
                            context.params.order_id,

                        round:
                            parsePositiveBusinessInteger(
                                context.params.round,
                            ),

                        subtask_id:
                            context.params.subtask_id,

                        attempt:
                            parsePositiveBusinessInteger(
                                context.params.attempt,
                            ),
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