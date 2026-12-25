import type { GatewayRouter } from "../http/router";

import { GatewayHttpError } from "../http/errors";

import { sendSuccess } from "../http/response";

import {
    sendBusinessTransactionResponse,
} from "../http/business-response";

import {
    handleRegisterAgent,
    handleUpdateAgentPrice,
    handleGetAgent,
    handleRetireAgent,
} from "../business/agent-handlers";

import {
    requireBusinessId,
} from "../business/identifiers";

import {
    requireExactFields,
} from "../business/validation";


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
 * 注册 Agent 相关的三个业务接口。
 *
 * 身份认证和操作权限由统一 HTTP Server 检查。
 * 具体业务参数由 Agent Handler 检查。
 */
export function registerAgentRoutes(
    router: GatewayRouter,
): void {
    router.register({
        method: "POST", path: "/api/v1/agents/:agent_id/retire", operation: "RetireAgent",
        async handler(context, response) {
            rejectUnexpectedQuery(context.parsed.query);
            context.getIdempotencyKey();
            requireExactFields(await context.readBody(), []);
            const result = await handleRetireAgent(context.principal,
                {agent_id: requireBusinessId(context.params.agent_id)},
                (operation, payload) => context.submit(operation, payload));
            sendBusinessTransactionResponse(response, context.request_id, result);
        },
    });

    /**
     * 注册 Agent。
     */
    router.register({

        method: "POST",

        path: "/api/v1/agents",

        operation: "RegisterAgent",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const body = await context.readBody();

            const result = await handleRegisterAgent(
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


    /**
     * 修改 Agent 价格。
     *
     * 路径中的 agent_id 为权威目标标识。
     * 请求体不得指定不同的 Agent。
     */
    router.register({

        method: "PATCH",

        path: "/api/v1/agents/:agent_id/price",

        operation: "UpdateAgentPrice",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            context.getIdempotencyKey();

            const agentId = requireBusinessId(
                context.params.agent_id,
            );

            const body = requireExactFields(
                await context.readBody(),
                ["price"],
                ["agent_id", "org_id"],
            );

            if (
                Object.prototype.hasOwnProperty.call(
                    body,
                    "agent_id",
                ) &&
                body.agent_id !== agentId
            ) {

                throw new GatewayHttpError(
                    "INVALID_ARGUMENT",
                );
            }

            const result = await handleUpdateAgentPrice(
                context.principal,
                {
                    ...body,
                    agent_id: agentId,
                },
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


    /**
     * 查询 Agent。
     */
    router.register({

        method: "GET",

        path: "/api/v1/agents/:agent_id",

        operation: "GetAgent",

        async handler(context, response) {

            rejectUnexpectedQuery(
                context.parsed.query,
            );

            const agentId = requireBusinessId(
                context.params.agent_id,
            );

            const result = await handleGetAgent(
                {
                    agent_id: agentId,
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
