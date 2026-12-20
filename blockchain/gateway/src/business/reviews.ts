import type {
    GatewayPrincipal,
} from "../auth/principal";

import type {
    StartReviewRequest,
    SubmitVoteRequest,
} from "../types/business";

import {
    GatewayHttpError,
} from "../http/errors";

import {
    normalizeStartReviewRequest,
} from "./normalize";

import {
    requireBusinessId,
    requireBusinessIdArray,
    requirePositiveInteger,
    requireNonNegativeInteger,
    requireSha256,
} from "./identifiers";

import {
    requireExactFields,
    requireBusinessText,
    requireUniqueStrings,
    invalidBusinessArgument,
} from "./validation";


/**
 * 发起验收。
 *
 * 复用此前已经实现的交付物清单摘要校验。
 */
export function normalizeReviewStartRequest(
    value: unknown,
    principal: GatewayPrincipal,
): StartReviewRequest {

    if (principal.role !== "PLATFORM_SERVICE") {
        throw new GatewayHttpError("FORBIDDEN");
    }

    const request =
        normalizeStartReviewRequest(value);

    if (
        request.round > 2 ||
        request.manifest.length === 0
    ) {
        return invalidBusinessArgument();
    }

    return request;
}


/**
 * 提交验收投票。
 *
 * 不接受调用方自行声明投票人身份。
 * 投票资格及最终裁决由链码判断。
 */
export function normalizeSubmitVoteRequest(
    value: unknown,
    principal: GatewayPrincipal,
): SubmitVoteRequest {

    if (
        principal.role !== "CLIENT" &&
        principal.role !== "AI_REVIEWER" &&
        principal.role !== "SUPERVISOR"
    ) {
        throw new GatewayHttpError("FORBIDDEN");
    }

    const object = requireExactFields(
        value,
        [
            "review_id",
            "round",
            "artifact_manifest_hash",
            "decision",
        ],
        [
            "comment",
            "rejected_artifact_ids",
            "score",
            "report_hash",
        ],
    );

    const round =
        requirePositiveInteger(object.round);

    if (round > 2) {
        return invalidBusinessArgument();
    }

    const decision =
        requireBusinessText(object.decision);

    const hasScore =
        Object.hasOwn(object, "score");

    const hasReportHash =
        Object.hasOwn(object, "report_hash");

    if (
        principal.role !== "AI_REVIEWER" &&
        (hasScore || hasReportHash)
    ) {
        throw new GatewayHttpError("FORBIDDEN");
    }

    const result: SubmitVoteRequest = {

        review_id: requireBusinessId(
            object.review_id,
        ),

        round,

        artifact_manifest_hash: requireSha256(
            object.artifact_manifest_hash,
        ),

        decision,

        ...(
            Object.hasOwn(object, "comment")
                ? {
                    comment: requireBusinessText(
                        object.comment,
                        true,
                    ),
                }
                : {}
        ),

        ...(
            Object.hasOwn(
                object,
                "rejected_artifact_ids",
            )
                ? {
                    rejected_artifact_ids:
                        requireUniqueStrings(
                            requireBusinessIdArray(
                                object.rejected_artifact_ids,
                            ),
                        ),
                }
                : {}
        ),

        ...(
            hasScore
                ? {
                    score: requireNonNegativeInteger(
                        object.score,
                    ),
                }
                : {}
        ),

        ...(
            hasReportHash
                ? {
                    report_hash: requireSha256(
                        object.report_hash,
                    ),
                }
                : {}
        ),
    };

    return Object.freeze(result);
}


export function normalizeGetReviewRequest(
    value: unknown,
): Readonly<{ review_id: string }> {

    const object = requireExactFields(
        value,
        ["review_id"],
    );

    return Object.freeze({
        review_id: requireBusinessId(
            object.review_id,
        ),
    });
}


export function normalizeGetSettlementRequest(
    value: unknown,
): Readonly<{ order_id: string }> {

    const object = requireExactFields(
        value,
        ["order_id"],
    );

    return Object.freeze({
        order_id: requireBusinessId(
            object.order_id,
        ),
    });
}