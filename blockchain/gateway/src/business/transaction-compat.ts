import {
    GatewayHttpError,
} from "../http/errors";

import {
    validateStoredBusinessRefs,
    primaryBusinessReference,
} from "../storage/business-refs";

import {
    SUBMIT_OPERATIONS,
} from "../fabric/contract";

import type {
    SubmitOperation,
} from "../fabric/contract";


const BUSINESS_OPERATIONS =
    new Set<string>(
        Object.values(SUBMIT_OPERATIONS),
    );


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


/**
 * 将交易查询结果适配为 Backend 所需格式。
 *
 * 不伪造跨身份业务关联信息。
 * 不将 Fabric 通用交易类型当作业务操作。
 * 不修改交易验证状态。
 */
export function normalizeCompatibleTransaction(
    source: Readonly<Record<string, unknown>>,
): Readonly<Record<string, unknown>> {

    const result: Record<string, unknown> = {};

    for (const field of [

        "tx_id",
        "channel",
        "block_number",
        "validation_status",
        "validation_code",
        "original_receipt",

    ]) {

        if (Object.hasOwn(source, field)) {

            result[field] = source[field];
        }
    }

    const operation = source.tx_type;

    if (
        typeof operation !== "string" ||
        !BUSINESS_OPERATIONS.has(operation)
    ) {

        if (
            typeof operation === "string" &&
            operation.length > 0
        ) {

            result.fabric_tx_type = operation;
        }

        return Object.freeze(result);
    }

    const refs = validateStoredBusinessRefs(

        operation as SubmitOperation,

        source.business_refs,
    );

    if (refs === undefined) {

        return Object.freeze(result);
    }

    const primaryId = primaryBusinessReference(

        operation as SubmitOperation,

        refs,
    );

    if (source.business_id !== primaryId) {

        return invalidResponse();
    }

    result.tx_type = operation;

    result.business_id = primaryId;

    result.chaincode_business_id = primaryId;

    result.business_reference_source = "LOCAL_REQUEST";

    result.business_refs = refs;

    if (operation === "SubmitEvidence") {

        result.business_id = refs.artifact_id;

        result.artifact_id = refs.artifact_id;

        result.version = refs.version;
    }

    if (operation === "RecordFailure") {

        result.business_id = refs.execution_id;

        result.execution_id = refs.execution_id;

        result.round = refs.round;

        result.attempt = refs.attempt;

        result.subtask_id = refs.subtask_id;
    }

    return Object.freeze(result);
}