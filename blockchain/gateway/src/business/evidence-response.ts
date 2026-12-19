import {
    GatewayHttpError,
} from "../http/errors";

import {
    requireSha256,
} from "./identifiers";

import {
    requireBusinessObject,
} from "./validation";

import type {
    VerifyEvidenceRequest,
} from "./evidence";


export interface EvidenceVerificationResult {

    readonly order_id: string;

    readonly artifact_id: string;

    readonly version: number;

    readonly stored_sha256: string;

    readonly submitted_sha256: string;

    readonly matched: boolean;

    readonly tx_id: string;
}


function invalidResponse(): never {

    throw new GatewayHttpError(
        "SERVICE_UNAVAILABLE",
    );
}


/**
 * 校验证据核验响应的一致性。
 *
 * Gateway 独立比较两份摘要，
 * 不盲目信任返回的 matched 字段。
 */
export function normalizeEvidenceVerificationResponse(
    request: VerifyEvidenceRequest,
    response: unknown,
): EvidenceVerificationResult {

    try {

        const object =
            requireBusinessObject(response);

        if (
            object.order_id !== request.order_id ||
            object.artifact_id !== request.artifact_id ||
            object.version !== request.version
        ) {

            return invalidResponse();
        }

        const storedHash =
            requireSha256(
                object.stored_sha256,
            );

        const submittedHash =
            requireSha256(
                object.submitted_sha256,
            );

        if (submittedHash !== request.sha256) {

            return invalidResponse();
        }

        const matched =
            storedHash === submittedHash;

        if (
            typeof object.matched !== "boolean" ||
            object.matched !== matched
        ) {

            return invalidResponse();
        }

        if (
            typeof object.tx_id !== "string" ||
            !/^[a-f0-9]{64}$/.test(object.tx_id)
        ) {

            return invalidResponse();
        }

        return Object.freeze({

            order_id: request.order_id,

            artifact_id: request.artifact_id,

            version: request.version,

            stored_sha256: storedHash,

            submitted_sha256: submittedHash,

            matched,

            tx_id: object.tx_id,
        });

    } catch (cause) {

        throw new GatewayHttpError(
            "SERVICE_UNAVAILABLE",
            null,
            cause,
        );
    }
}