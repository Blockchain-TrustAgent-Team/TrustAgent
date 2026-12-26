
/**
 * 校验链码返回的授权身份与原始票据。
 * 仅做响应适配，不在网关重新计票或判断资金终态。
 */
import {
    requireBusinessId,
    requireBusinessIdArray,
    requireNonNegativeInteger,
    requireSha256,
} from "./identifiers";

import {
    requireBusinessArray,
    requireBusinessText,
    requireExactFields,
    requireUniqueStrings,
    invalidBusinessArgument,
} from "./validation";

const ROLE_MSPS = {
    CLIENT: "Org1MSP",
    AI_REVIEWER: "Org4MSP",
    SUPERVISOR: "Org4MSP",
} as const;

type VoteRole = keyof typeof ROLE_MSPS;

const ROLES = [
    "CLIENT",
    "AI_REVIEWER",
    "SUPERVISOR",
] as const;

interface AuthorizedVoter {
    readonly voter_id: string;
    readonly owner_msp: string;
}

export function normalizeReviewVotingResponse(
    authorizedValue: unknown,
    votesValue: unknown,
    round: number,
    manifest: readonly { artifact_id: string }[],
) {
    const source = requireExactFields(authorizedValue, ROLES);

    const authorized = {} as Record<VoteRole, AuthorizedVoter>;

    for (const role of ROLES) {
        const entry = requireExactFields(
            source[role],
            ["voter_id", "owner_msp"],
        );

        if (entry.owner_msp !== ROLE_MSPS[role]) {
            return invalidBusinessArgument();
        }

        authorized[role] = Object.freeze({
            voter_id: requireBusinessId(entry.voter_id),
            owner_msp: ROLE_MSPS[role],
        });
    }

    const manifestIds = new Set(
        manifest.map(item => item.artifact_id)
    );

    const seenRoles = new Set<VoteRole>();
    const seenVoters = new Set<string>();

    const votes = requireBusinessArray(votesValue).map(value => {
        const vote = requireExactFields(
            value,
            ["round", "role", "voter_id", "decision", "tx_id"],
            ["comment", "rejected_artifact_ids", "score", "report_hash"],
        );

        const role = vote.role;

        if (
            role !== "CLIENT" &&
            role !== "AI_REVIEWER" &&
            role !== "SUPERVISOR"
        ) {
            return invalidBusinessArgument();
        }

        const voterId = requireBusinessId(vote.voter_id);
        const decision = vote.decision;

        if (
            vote.round !== round ||
            voterId !== authorized[role].voter_id ||
            seenRoles.has(role) ||
            seenVoters.has(voterId) ||
            (decision !== "APPROVE" && decision !== "REJECT")
        ) {
            return invalidBusinessArgument();
        }

        const result: Record<string, unknown> = {
            round,
            role,
            voter_id: voterId,
            decision,
            tx_id: requireSha256(vote.tx_id),
        };

        if (Object.hasOwn(vote, "comment")) {
            result.comment = requireBusinessText(
                vote.comment,
                true,
            );
        }

        if (Object.hasOwn(vote, "rejected_artifact_ids")) {
            const ids = requireUniqueStrings(
                requireBusinessIdArray(vote.rejected_artifact_ids),
            );

            if (
                decision !== "REJECT" ||
                ids.some(id => !manifestIds.has(id))
            ) {
                return invalidBusinessArgument();
            }

            result.rejected_artifact_ids = ids;
        }

        if (role === "AI_REVIEWER") {
            const score = requireNonNegativeInteger(vote.score);

            if (score > 100) {
                return invalidBusinessArgument();
            }

            result.score = score;
            result.report_hash = requireSha256(vote.report_hash);
        } else if (
            Object.hasOwn(vote, "score") ||
            Object.hasOwn(vote, "report_hash")
        ) {
            return invalidBusinessArgument();
        }

        seenRoles.add(role);
        seenVoters.add(voterId);

        return Object.freeze(result);
    });

    return Object.freeze({
        authorized_voters: Object.freeze(authorized),
        votes: Object.freeze(votes),
    });
}
