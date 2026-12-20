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
    handleSubmitEvidence,
    handleRecordFailure,
    handleVerifyEvidence,
} from "../business/evidence-handlers";


function rejectUnexpectedQuery(
    query: URLSearchParams,
): void {

    if ([...query.keys()].length > 0) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }
}


/**
 * URL 中的订单 ID 为权威目标。
 */
function mergeOrderId(

    orderId: string,

    value: unknown,

): Readonly<Record<string, unknown>> {

    const body =
        requireBusinessObject(value);

    if (
        Object.hasOwn(body, "order_id") &&
        body.order_id !== orderId
    ) {

        throw new GatewayHttpError(
            "INVALID_ARGUMENT",
        );
    }

    return {

        ...body,

        order_id: orderId,
    };
}


export function registerEvidenceRoutes(
    router: GatewayRouter,
): void {

    router.register({

        method: "POST",

        path: "/api/v1/orders/:order_id/evidence",

        operation: "SubmitEvidence",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const orderId =
                requireBusinessId(
                    context.params.order_id,
                );

            const payload = mergeOrderId(

                orderId,

                await context.readBody(),
            );

            const result =
                await handleSubmitEvidence(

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

        path: "/api/v1/evidence/verify",

        operation: "VerifyEvidence",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const result =
                await handleVerifyEvidence(

                    await context.readBody(),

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

        method: "POST",

        path: "/api/v1/orders/:order_id/failure",

        operation: "RecordFailure",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const orderId =
                requireBusinessId(
                    context.params.order_id,
                );

            const payload = mergeOrderId(

                orderId,

                await context.readBody(),
            );

            const result =
                await handleRecordFailure(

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
}