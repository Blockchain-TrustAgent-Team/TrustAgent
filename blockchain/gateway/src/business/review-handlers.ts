import type {
    GatewayPrincipal,
} from "../auth/principal";

import {
    normalizeReviewStartRequest,
    normalizeSubmitVoteRequest,
    normalizeGetReviewRequest,
    normalizeGetSettlementRequest,
} from "./reviews";

import {
    normalizeReviewResponse,
    normalizeSettlementResponse,
} from "./review-response";

import {
    executeBusinessWrite,
    type BusinessSubmitExecutor,
} from "./execution";


export type ReviewQueryExecutor = (
    operation: "GetReview" | "GetSettlement",
    payload: Readonly<Record<string, unknown>>,
) => Promise<unknown>;


export async function handleStartReview(
    principal: GatewayPrincipal,
    value: unknown,
    submit: BusinessSubmitExecutor,
) {

    const request =
        normalizeReviewStartRequest(
            value,
            principal,
        );

    return executeBusinessWrite(
        "StartReview",
        { ...request },
        submit,
    );
}


export async function handleSubmitVote(
    principal: GatewayPrincipal,
    value: unknown,
    submit: BusinessSubmitExecutor,
) {

    const request =
        normalizeSubmitVoteRequest(
            value,
            principal,
        );

    return executeBusinessWrite(
        "SubmitVote",
        { ...request },
        submit,
    );
}


export async function handleGetReview(
    value: unknown,
    evaluate: ReviewQueryExecutor,
) {

    const request =
        normalizeGetReviewRequest(value);

    const response = await evaluate(
        "GetReview",
        { ...request },
    );

    return normalizeReviewResponse(
        request.review_id,
        response,
    );
}


export async function handleGetSettlement(
    value: unknown,
    evaluate: ReviewQueryExecutor,
) {

    const request =
        normalizeGetSettlementRequest(value);

    const response = await evaluate(
        "GetSettlement",
        { ...request },
    );

    return normalizeSettlementResponse(
        request.order_id,
        response,
    );
}