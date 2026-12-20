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
    requireBusinessId,
} from "../business/identifiers";

import {
    requireBusinessObject,
} from "../business/validation";

import {
    handleStartReview,
    handleSubmitVote,
    handleGetReview,
    handleGetSettlement,
} from "../business/review-handlers";


function rejectUnexpectedQuery(
    query: URLSearchParams,
): void {

    if ([...query.keys()].length > 0) {
        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }
}


function mergeIdentifier(
    field: "order_id" | "review_id",
    identifier: string,
    value: unknown,
): Readonly<Record<string, unknown>> {

    const body =
        requireBusinessObject(value);

    if (
        Object.hasOwn(body, field) &&
        body[field] !== identifier
    ) {
        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return {
        ...body,
        [field]: identifier,
    };
}


export function registerReviewRoutes(
    router: GatewayRouter,
): void {

    router.register({

        method: "POST",

        path: "/api/v1/orders/:order_id/reviews",

        operation: "StartReview",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const orderId =
                requireBusinessId(
                    context.params.order_id,
                );

            const payload = mergeIdentifier(
                "order_id",
                orderId,
                await context.readBody(),
            );

            const result =
                await handleStartReview(
                    context.principal,
                    payload,
                    (operation, body) =>
                        context.submit(
                            operation,
                            body,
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

        method: "POST",

        path: "/api/v1/reviews/:review_id/votes",

        operation: "SubmitVote",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const reviewId =
                requireBusinessId(
                    context.params.review_id,
                );

            const payload = mergeIdentifier(
                "review_id",
                reviewId,
                await context.readBody(),
            );

            const result =
                await handleSubmitVote(
                    context.principal,
                    payload,
                    (operation, body) =>
                        context.submit(
                            operation,
                            body,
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

        path: "/api/v1/reviews/:review_id",

        operation: "GetReview",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result =
                await handleGetReview(
                    {
                        review_id:
                            requireBusinessId(
                                context.params.review_id,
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

        path: "/api/v1/orders/:order_id/settlement",

        operation: "GetSettlement",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result =
                await handleGetSettlement(
                    {
                        order_id:
                            requireBusinessId(
                                context.params.order_id,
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