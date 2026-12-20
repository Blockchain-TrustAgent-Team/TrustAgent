import {
    GatewayHttpError,
} from "../http/errors";

import {
    requireBusinessId,
    requirePointAmount,
} from "./identifiers";

import {
    requireBusinessArray,
    requireBusinessObject,
    requireExactFields,
} from "./validation";


export interface SettlementDistribution {

    readonly org_id: string;

    readonly amount: number;
}


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


/**
 * 校验链码返回的真实分账明细。
 *
 * 不自行计算各组织应得金额，
 * 不补造缺失组织，
 * 不修改链码返回的分账顺序。
 */
export function normalizeSettlementDistributions(
    value: unknown,
    totalAmount: unknown,
): readonly SettlementDistribution[] {

    try {

        const expectedTotal =
            requirePointAmount(totalAmount);

        const source =
            requireBusinessArray(value);

        const organizations =
            new Set<string>();

        let sum = 0;

        const distributions = source.map(entry => {

            const object =
                requireBusinessObject(entry);

            requireExactFields(
                object,
                ["org_id", "amount"],
            );

            const orgId =
                requireBusinessId(
                    object.org_id,
                );

            if (
                orgId !== "ORG-002" &&
                orgId !== "ORG-003"
            ) {

                return invalidResponse();
            }

            if (organizations.has(orgId)) {

                return invalidResponse();
            }

            organizations.add(orgId);

            const amount =
                requirePointAmount(
                    object.amount,
                );

            sum += amount;

            if (!Number.isSafeInteger(sum)) {

                return invalidResponse();
            }

            return Object.freeze({

                org_id: orgId,

                amount,
            });
        });

        if (
            distributions.length === 0 ||
            sum !== expectedTotal
        ) {

            return invalidResponse();
        }

        return Object.freeze(distributions);

    } catch (cause) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
            null,
            cause,
        );
    }
}