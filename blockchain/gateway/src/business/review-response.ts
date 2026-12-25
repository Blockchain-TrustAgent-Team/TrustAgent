import {
    GatewayHttpError,
} from "../http/errors";

import {
    requireBusinessId,
    requirePositiveInteger,
    requirePointAmount,
    requireSha256,
} from "./identifiers";

import {
    requireBusinessObject,
    requireBusinessArray,
    requireBusinessText,
} from "./validation";

import {
    normalizeArtifactManifest,
    computeArtifactManifestHash,
} from "./hashes";

import {
    normalizeSettlementDistributions,
} from "./distribution-response";


function invalidResponse(): never {
    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


function requireTransactionId(
    value: unknown,
): string {

    if (
        typeof value !== "string" ||
        !/^[a-f0-9]{64}$/.test(value)
    ) {
        return invalidResponse();
    }

    return value;
}


/**
 * 投影当前已知的验收记录字段。
 */
export function normalizeReviewResponse(
    expectedReviewId: string,
    response: unknown,
): Readonly<Record<string, unknown>> {

    try {

        const object =
            requireBusinessObject(response);

        const reviewId =
            requireBusinessId(object.review_id);

        if (reviewId !== expectedReviewId) {
            return invalidResponse();
        }

        const round =
            requirePositiveInteger(object.round);

        if (round > 2) {
            return invalidResponse();
        }

        const manifestHash =
            requireSha256(
                object.artifact_manifest_hash,
            );

        const result: Record<string, unknown> = {

            review_id: reviewId,

            order_id: requireBusinessId(
                object.order_id,
            ),

            round,

            artifact_manifest_hash: manifestHash,
        };

        if (Object.hasOwn(object, "manifest")) {

            const manifest =
                normalizeArtifactManifest(
                    object.manifest,
                );

            if (
                manifest.length === 0 ||
                computeArtifactManifestHash(
                    manifest,
                ) !== manifestHash
            ) {
                return invalidResponse();
            }

            result.manifest = manifest;
        }

        for (const field of [
            "status",
            "decision",
            "created_at",
            "updated_at",
        ]) {

            if (Object.hasOwn(object, field)) {

                result[field] =
                    requireBusinessText(
                        object[field],
                    );
            }
        }

        if (Object.hasOwn(object, "start_tx_id")) {

            result.start_tx_id =
                requireTransactionId(
                    object.start_tx_id,
                );
        }

        if (Object.hasOwn(object, 'review_policy')) {
            if (!['MULTI_V1', 'BUYER_V1'].includes(object.review_policy as string)) return invalidResponse();
            result.review_policy = object.review_policy;
        }

        if (Object.hasOwn(object, "votes")) {
            const roles = new Set<string>();
            const voters = new Set<string>();
            const votes = requireBusinessArray(object.votes);
            if (votes.length > 3) return invalidResponse();
            result.votes = votes.map(value => {
                const vote = requireBusinessObject(value);
                const role = requireBusinessText(vote.role);
                const voter = requireBusinessId(vote.voter_id);
                const decision = requireBusinessText(vote.decision);
                if (!["CLIENT", "AI_REVIEWER", "SUPERVISOR"].includes(role)
                    || !["APPROVE", "REJECT"].includes(decision)
                    || vote.round !== round || roles.has(role) || voters.has(voter)) {
                    return invalidResponse();
                }
                roles.add(role);
                voters.add(voter);
                const projected: Record<string, unknown> = {
                    round, role, voter_id: voter, decision,
                    tx_id: requireTransactionId(vote.tx_id),
                };
                if (Object.hasOwn(vote, "comment")) {
                    projected.comment = requireBusinessText(vote.comment, true);
                }
                if (role === "AI_REVIEWER") {
                    const score = requirePointAmount(vote.score);
                    if (score > 100) return invalidResponse();
                    projected.score = score;
                    projected.report_hash = requireSha256(vote.report_hash);
                }
                if (Object.hasOwn(vote, "rejected_artifact_ids")) {
                    if (decision !== "REJECT") return invalidResponse();
                    const ids = requireBusinessArray(vote.rejected_artifact_ids).map(requireBusinessId);
                    if (new Set(ids).size !== ids.length) return invalidResponse();
                    projected.rejected_artifact_ids = ids;
                }
                return Object.freeze(projected);
            });
        }

        return Object.freeze(result);

    } catch (cause) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
            null,
            cause,
        );
    }
}


/**
 * 结算查询的临时最小响应适配。
 *
 * 不自行计算结算金额，
 * 不根据订单金额推测实际到账金额。
 */
export function normalizeSettlementResponse(
    expectedOrderId: string,
    response: unknown,
): Readonly<Record<string, unknown>> {

    try {

        const object =
            requireBusinessObject(response);

        const orderId =
            requireBusinessId(object.order_id);

        if (orderId !== expectedOrderId) {
            return invalidResponse();
        }

        const result: Record<string, unknown> = {
            order_id: orderId,
        };

        for (const field of [
            "settlement_id",
            "review_id",
        ]) {

            if (Object.hasOwn(object, field)) {

                result[field] =
                    requireBusinessId(
                        object[field],
                    );
            }
        }

        for (const field of [
            "status",
            "created_at",
            "settled_at",
            "refund_reason",
        ]) {

            if (Object.hasOwn(object, field)) {

                result[field] =
                    requireBusinessText(
                        object[field],
                    );
            }
        }

        for (const field of [
            "total_amount",
            "settled_amount",
            "refund_amount",
        ]) {

            if (Object.hasOwn(object, field)) {

                result[field] =
                    requirePointAmount(
                        object[field],
                    );
            }
        }

        if (Object.hasOwn(object, "distributions")) {

            result.distributions =
                normalizeSettlementDistributions(
                    object.distributions,
                    object.total_amount,
                );
        }

        if (object.status === "SETTLED") {

            if (
                !Object.hasOwn(result, "distributions") ||
                !Object.hasOwn(result, "total_amount")
            ) {

                return invalidResponse();
            }

            result.settlement_id =
                requireBusinessId(
                    object.settlement_id,
                );

            result.review_id =
                requireBusinessId(
                    object.review_id,
                );

            result.settlement_tx_id =
                requireTransactionId(
                    object.settlement_tx_id,
                );
        }

        let hasTransaction = false;

        for (const field of [
            "tx_id",
            "settlement_tx_id",
            "refund_tx_id",
        ]) {

            if (Object.hasOwn(object, field)) {

                result[field] =
                    requireTransactionId(
                        object[field],
                    );

                hasTransaction = true;
            }
        }

        if (!hasTransaction) {
            return invalidResponse();
        }

        return Object.freeze(result);

    } catch (cause) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
            null,
            cause,
        );
    }
}
