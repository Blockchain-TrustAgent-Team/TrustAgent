import {

    GatewayHttpError,

} from "../http/errors";


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


/**
 * 校验 Agent 查询结果的必要字段。
 *
 * 暂时保留链码返回的其他业务字段，
 * 待正式接口合并后确定公开字段白名单。
 */

export function normalizeAgentResponse(

    expectedAgentId: string,

    response: unknown,

): Readonly<Record<string, unknown>> {

    if (

        response === null ||

        typeof response !== "object" ||

        Array.isArray(response)

    ) {

        return invalidResponse();
    }

    const object =
        response as Record<string, unknown>;

    if (object.agent_id !== expectedAgentId) {

        return invalidResponse();
    }

    if (

        typeof object.org_id !== "string" ||

        !/^ORG-00[23]$/.test(object.org_id)

    ) {

        return invalidResponse();
    }

    if (

        typeof object.name !== "string" ||

        object.name.trim().length === 0

    ) {

        return invalidResponse();
    }

    if (

        typeof object.price !== "number" ||

        !Number.isSafeInteger(object.price) ||

        object.price < 0 ||

        Object.is(object.price, -0)

    ) {

        return invalidResponse();
    }

    if (

        !Array.isArray(object.capabilities) ||

        object.capabilities.length === 0 ||

        !object.capabilities.every(

            item =>
                typeof item === "string" &&
                item.trim().length > 0,

        )

    ) {

        return invalidResponse();
    }

    const result: Record<string, unknown> = {

        agent_id: object.agent_id,

        org_id: object.org_id,

        name: object.name,

        price: object.price,

        capabilities: Object.freeze([
            ...object.capabilities,
        ]),
    };

    /**
     * 仅公开当前已知的业务字段。
     * 未知内部字段不直接转发。
     */

    const optionalFields = [

        "description",

        "service_key",

        "status",

        "created_at",

        "updated_at",

        "registration_tx_id",

        "price_tx_id",
        "retirement_tx_id",
        "retired_at",
    ];

    for (const field of optionalFields) {

        if (
            Object.prototype.hasOwnProperty.call(
                object,
                field,
            )
        ) {

            if (typeof object[field] !== "string") {

                return invalidResponse();
            }

            result[field] = object[field];
        }
    }

    return Object.freeze(result);
}
