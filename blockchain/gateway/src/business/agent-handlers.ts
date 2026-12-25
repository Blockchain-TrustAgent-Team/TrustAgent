import type {

    GatewayPrincipal,

} from "../auth/principal";

import {

    normalizeRegisterAgentRequest,

    normalizeUpdateAgentPriceRequest,
    normalizeRetireAgentRequest,

    normalizeGetAgentRequest,

} from "./agents";

import {

    normalizeAgentResponse,

} from "./agent-response";

import {

    executeBusinessWrite,

    type BusinessSubmitExecutor,

} from "./execution";


export type AgentQueryExecutor = (

    operation: "GetAgent",

    payload: Readonly<Record<string, unknown>>,

) => Promise<unknown>;


export async function handleRegisterAgent(

    principal: GatewayPrincipal,

    value: unknown,

    submit: BusinessSubmitExecutor,

) {

    const request = normalizeRegisterAgentRequest(

        value,

        principal,
    );

    return executeBusinessWrite(

        "RegisterAgent",

        { ...request },

        submit,
    );
}


export async function handleUpdateAgentPrice(

    principal: GatewayPrincipal,

    value: unknown,

    submit: BusinessSubmitExecutor,

) {

    const request =
        normalizeUpdateAgentPriceRequest(

            value,

            principal,
        );

    return executeBusinessWrite(

        "UpdateAgentPrice",

        { ...request },

        submit,
    );
}


export async function handleGetAgent(

    value: unknown,

    evaluate: AgentQueryExecutor,

) {

    const request =
        normalizeGetAgentRequest(value);

    const response = await evaluate(

        "GetAgent",

        { ...request },
    );

    return normalizeAgentResponse(

        request.agent_id,

        response,
    );
}

export async function handleRetireAgent(principal: GatewayPrincipal, value: unknown, submit: BusinessSubmitExecutor) {
    const request = normalizeRetireAgentRequest(value, principal);
    return executeBusinessWrite("RetireAgent", {...request}, submit);
}
