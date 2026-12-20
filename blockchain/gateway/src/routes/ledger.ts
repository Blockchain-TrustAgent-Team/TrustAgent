/**
 * Gateway 对外账本查询接口。
 *
 * 仅返回真实 Fabric 账本数据。
 */

import { LEDGER_OPERATIONS } from "../auth/permissions";

import type { GatewayRouter } from "../http/router";

import { GatewayHttpError } from "../http/errors";

import { sendSuccess } from "../http/response";

import {
    normalizeCompatibleTransaction,
} from "../business/transaction-compat";


const MAX_UINT64 = 18446744073709551615n;


function parseBlockNumber(value: string): string {

    if (
        !/^(0|[1-9][0-9]{0,19})$/.test(value) ||
        BigInt(value) > MAX_UINT64
    ) {

        throw new GatewayHttpError("INVALID_ARGUMENT");
    }

    return value;
}


function parseTransactionId(value: string): string {

    if (!/^[a-f0-9]{64}$/.test(value)) {

        throw new GatewayHttpError("INVALID_ARGUMENT");
    }

    return value;
}


function rejectUnexpectedQuery(
    query: URLSearchParams,
): void {

    if ([...query.keys()].length > 0) {

        throw new GatewayHttpError("INVALID_ARGUMENT");
    }
}


function requireObject(
    value: unknown,
): Record<string, unknown> {

    if (
        value === null ||
        typeof value !== "object" ||
        Array.isArray(value)
    ) {

        throw new GatewayHttpError("SERVICE_UNAVAILABLE");
    }

    return value as Record<string, unknown>;
}


/**
 * 注册账本查询接口及 Backend 兼容路径。
 */
export function registerLedgerRoutes(
    router: GatewayRouter,
): void {

    router.register({

        method: "GET",

        path: "/api/v1/ledger/overview",

        operation: LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW,

        async handler(context, response) {

            rejectUnexpectedQuery(context.parsed.query);

            const result = requireObject(

                await context.ledger(

                    LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW,

                    {},
                ),
            );

            if (
                typeof result.channel !== "string" ||
                typeof result.height !== "string" ||
                !/^(0|[1-9][0-9]*)$/.test(result.height)
            ) {

                throw new GatewayHttpError(
                    "SERVICE_UNAVAILABLE",
                );
            }

            sendSuccess(
                response,
                context.request_id,
                result,
            );
        },
    });

    router.register({

        method: "GET",

        path: "/api/v1/overview",

        operation: LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW,

        async handler(context, response) {

            rejectUnexpectedQuery(context.parsed.query);

            const result = requireObject(

                await context.ledger(

                    LEDGER_OPERATIONS.GET_LEDGER_OVERVIEW,

                    {},
                ),
            );

            if (
                typeof result.channel !== "string" ||
                typeof result.height !== "string" ||
                !/^(0|[1-9][0-9]*)$/.test(result.height)
            ) {

                throw new GatewayHttpError(
                    "SERVICE_UNAVAILABLE",
                );
            }

            sendSuccess(
                response,
                context.request_id,
                result,
            );
        },
    });


    router.register({

        method: "GET",

        path: "/api/v1/ledger/blocks/:number",

        operation: LEDGER_OPERATIONS.GET_LEDGER_BLOCK,

        async handler(context, response) {

            rejectUnexpectedQuery(context.parsed.query);

            const blockNumber = parseBlockNumber(
                context.params.number,
            );

            const result = requireObject(

                await context.ledger(

                    LEDGER_OPERATIONS.GET_LEDGER_BLOCK,

                    {
                        block_number: blockNumber,
                    },
                ),
            );

            if (result.block_number !== blockNumber) {

                throw new GatewayHttpError(
                    "SERVICE_UNAVAILABLE",
                );
            }

            sendSuccess(
                response,
                context.request_id,
                result,
            );
        },
    });

    router.register({

        method: "GET",

        path: "/api/v1/blocks/:number",

        operation: LEDGER_OPERATIONS.GET_LEDGER_BLOCK,

        async handler(context, response) {

            rejectUnexpectedQuery(context.parsed.query);

            const blockNumber = parseBlockNumber(
                context.params.number,
            );

            const result = requireObject(

                await context.ledger(

                    LEDGER_OPERATIONS.GET_LEDGER_BLOCK,

                    {
                        block_number: blockNumber,
                    },
                ),
            );

            if (result.block_number !== blockNumber) {

                throw new GatewayHttpError(
                    "SERVICE_UNAVAILABLE",
                );
            }

            sendSuccess(
                response,
                context.request_id,
                result,
            );
        },
    });


    for (const path of [
        "/api/v1/ledger/transactions/:tx_id",
        "/api/v1/transactions/:tx_id",
    ]) {

    router.register({

        method: "GET",

        path,

        operation: LEDGER_OPERATIONS.GET_LEDGER_TRANSACTION,

        async handler(context, response) {

            rejectUnexpectedQuery(context.parsed.query);

            const txId = parseTransactionId(
                context.params.tx_id,
            );

            const result = requireObject(

                await context.ledger(

                    LEDGER_OPERATIONS.GET_LEDGER_TRANSACTION,

                    {
                        tx_id: txId,
                    },
                ),
            );

            if (result.tx_id !== txId) {

                throw new GatewayHttpError(
                    "SERVICE_UNAVAILABLE",
                );
            }

            if (
                result.validation_status !== "PENDING" &&
                result.validation_status !== "VALID" &&
                result.validation_status !== "INVALID" &&
                result.validation_status !== "UNKNOWN"
            ) {

                throw new GatewayHttpError(
                    "SERVICE_UNAVAILABLE",
                );
            }

            const data =
                path === "/api/v1/transactions/:tx_id"
                    ? normalizeCompatibleTransaction(result)
                    : result;

            sendSuccess(
                response,
                context.request_id,
                data,
            );
        },
    });

    }
}