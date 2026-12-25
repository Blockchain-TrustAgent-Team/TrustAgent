import type {

    RegisterAgentRequest,

    UpdateAgentPriceRequest,

} from "../types/business";

import type {

    GatewayPrincipal,

} from "../auth/principal";

import {

    GatewayHttpError,

} from "../http/errors";

import {

    requireBusinessId,

    requirePointAmount,

} from "./identifiers";

import {

    invalidBusinessArgument,

    requireExactFields,

    requireBusinessText,

    requireBusinessTextArray,

    requireUniqueStrings,

} from "./validation";


/**
 * Agent 管理操作仅允许服务提供方执行。
 */

function assertProvider(

    principal: GatewayPrincipal,

): void {

    if (principal.role !== "PROVIDER") {

        throw new GatewayHttpError(
            "FORBIDDEN",
        );
    }
}


/**
 * 如果请求显式包含 org_id，
 * 必须与已认证身份所属组织一致。
 *
 * 不允许通过请求体切换签名组织。
 */

function validateOrganization(

    value: unknown,

    principal: GatewayPrincipal,

): string {

    const orgId = requireBusinessId(value);

    if (orgId !== principal.org_id) {

        throw new GatewayHttpError(
            "FORBIDDEN",
        );
    }

    return orgId;
}


/**
 * 注册 Agent。
 */

export function normalizeRegisterAgentRequest(

    value: unknown,

    principal: GatewayPrincipal,

): RegisterAgentRequest {

    assertProvider(principal);

    const object = requireExactFields(

        value,

        [
            "agent_id",
            "name",
            "capabilities",
            "price",
        ],

        [
            "org_id",
            "description",
            "service_key",
        ],
    );

    const capabilities = requireUniqueStrings(

        requireBusinessTextArray(
            object.capabilities,
        ),
    );

    if (capabilities.length === 0) {

        return invalidBusinessArgument();
    }

    const result: RegisterAgentRequest = {

        agent_id: requireBusinessId(
            object.agent_id,
        ),

        name: requireBusinessText(
            object.name,
        ),

        capabilities,

        price: requirePointAmount(
            object.price,
        ),

        ...(
            Object.prototype.hasOwnProperty.call(
                object,
                "org_id",
            )
                ? {
                    org_id: validateOrganization(
                        object.org_id,
                        principal,
                    ),
                }
                : {}
        ),

        ...(
            Object.prototype.hasOwnProperty.call(
                object,
                "description",
            )
                ? {
                    description: requireBusinessText(
                        object.description,
                        true,
                    ),
                }
                : {}
        ),

        ...(
            Object.prototype.hasOwnProperty.call(
                object,
                "service_key",
            )
                ? {
                    service_key: requireBusinessText(
                        object.service_key,
                    ),
                }
                : {}
        ),
    };

    return Object.freeze(result);
}


/**
 * 修改 Agent 价格。
 *
 * 不在 Gateway 中直接修改 Agent 数据，
 * 也不修改已经锁定的历史订单报价。
 */

export function normalizeUpdateAgentPriceRequest(

    value: unknown,

    principal: GatewayPrincipal,

): UpdateAgentPriceRequest {

    assertProvider(principal);

    const object = requireExactFields(

        value,

        [
            "agent_id",
            "price",
        ],

        [
            "org_id",
        ],
    );

    const result: UpdateAgentPriceRequest = {

        agent_id: requireBusinessId(
            object.agent_id,
        ),

        price: requirePointAmount(
            object.price,
        ),

        ...(
            Object.prototype.hasOwnProperty.call(
                object,
                "org_id",
            )
                ? {
                    org_id: validateOrganization(
                        object.org_id,
                        principal,
                    ),
                }
                : {}
        ),
    };

    return Object.freeze(result);
}

export function normalizeRetireAgentRequest(value: unknown, principal: GatewayPrincipal) {
    assertProvider(principal);
    const object = requireExactFields(value, ["agent_id"], ["org_id"]);
    return Object.freeze({agent_id: requireBusinessId(object.agent_id),
        ...(Object.hasOwn(object, "org_id") ? {org_id: validateOrganization(object.org_id, principal)} : {})});
}


/**
 * Agent 查询参数。
 */

export function normalizeGetAgentRequest(

    value: unknown,

): Readonly<{ agent_id: string }> {

    const object = requireExactFields(

        value,

        ["agent_id"],
    );

    return Object.freeze({

        agent_id: requireBusinessId(
            object.agent_id,
        ),
    });
}
