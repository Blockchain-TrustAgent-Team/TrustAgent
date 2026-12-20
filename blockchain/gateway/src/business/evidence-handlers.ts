import type {
    GatewayPrincipal,
} from "../auth/principal";

import {
    normalizeSubmitEvidenceRequest,
    normalizeRecordFailureRequest,
    normalizeVerifyEvidenceRequest,
} from "./evidence";

import {
    normalizeEvidenceVerificationResponse,
} from "./evidence-response";

import {
    executeBusinessWrite,
    type BusinessSubmitExecutor,
} from "./execution";


export type EvidenceQueryExecutor = (

    operation: "VerifyEvidence",

    payload: Readonly<Record<string, unknown>>,

) => Promise<unknown>;


/**
 * 提交交付物存证。
 */
export async function handleSubmitEvidence(

    principal: GatewayPrincipal,

    value: unknown,

    submit: BusinessSubmitExecutor,

) {

    const request =
        normalizeSubmitEvidenceRequest(
            value,
            principal,
        );

    return executeBusinessWrite(

        "SubmitEvidence",

        { ...request },

        submit,
    );
}


/**
 * 记录已经确认的执行失败。
 *
 * Gateway 不单独调用退款操作，
 * 失败次数及退款由链码原子处理。
 */
export async function handleRecordFailure(

    principal: GatewayPrincipal,

    value: unknown,

    submit: BusinessSubmitExecutor,

) {

    const request =
        normalizeRecordFailureRequest(
            value,
            principal,
        );

    return executeBusinessWrite(

        "RecordFailure",

        { ...request },

        submit,
    );
}


/**
 * 核验指定版本的交付物摘要。
 *
 * 只执行查询，不产生新交易。
 */
export async function handleVerifyEvidence(

    value: unknown,

    evaluate: EvidenceQueryExecutor,

) {

    const request =
        normalizeVerifyEvidenceRequest(value);

    const response = await evaluate(

        "VerifyEvidence",

        { ...request },
    );

    return normalizeEvidenceVerificationResponse(

        request,

        response,
    );
}