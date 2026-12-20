import type {
    GatewayPrincipal,
} from "../auth/principal";

import type {
    SubmitEvidenceRequest,
    RecordFailureRequest,
} from "../types/business";

import {
    GatewayHttpError,
} from "../http/errors";

import {
    requireBusinessId,
    requirePositiveInteger,
    requireSha256,
} from "./identifiers";

import {
    requireExactFields,
    requireBusinessText,
    invalidBusinessArgument,
} from "./validation";


export interface VerifyEvidenceRequest {

    readonly order_id: string;

    readonly artifact_id: string;

    readonly version: number;

    readonly sha256: string;
}


function assertExecutionPrincipal(
    principal: GatewayPrincipal,
): void {

    if (
        principal.role !== "ORG_SERVICE" ||
        (
            principal.org_id !== "ORG-002" &&
            principal.org_id !== "ORG-003"
        )
    ) {

        throw new GatewayHttpError(
            "FORBIDDEN",
        );
    }
}


/**
 * 校验交付物存证请求。
 *
 * Agent 与订单子任务的真实归属
 * 仍由链码进行最终校验。
 */
export function normalizeSubmitEvidenceRequest(
    value: unknown,
    principal: GatewayPrincipal,
): SubmitEvidenceRequest {

    assertExecutionPrincipal(principal);

    const object = requireExactFields(

        value,

        [
            "order_id",
            "round",
            "subtask_id",
            "agent_id",
            "artifact_id",
            "version",
            "sha256",
            "kind",
        ],
    );

    return Object.freeze({

        order_id: requireBusinessId(
            object.order_id,
        ),

        round: requirePositiveInteger(
            object.round,
        ),

        subtask_id: requireBusinessId(
            object.subtask_id,
        ),

        agent_id: requireBusinessId(
            object.agent_id,
        ),

        artifact_id: requireBusinessId(
            object.artifact_id,
        ),

        version: requirePositiveInteger(
            object.version,
        ),

        sha256: requireSha256(
            object.sha256,
        ),

        kind: requireBusinessText(
            object.kind,
        ),
    });
}


/**
 * 校验已确认的执行失败记录。
 *
 * 通信超时及未知状态不能直接作为
 * 已确认执行失败的证据。
 */
export function normalizeRecordFailureRequest(
    value: unknown,
    principal: GatewayPrincipal,
): RecordFailureRequest {

    assertExecutionPrincipal(principal);

    const object = requireExactFields(

        value,

        [
            "order_id",
            "round",
            "subtask_id",
            "attempt",
            "execution_id",
            "error_code",
        ],
    );

    const attempt =
        requirePositiveInteger(
            object.attempt,
        );

    if (attempt > 2) {

        return invalidBusinessArgument();
    }

    const errorCode =
        requireBusinessText(
            object.error_code,
        );

    const unconfirmedCodes = new Set([

        "TIMEOUT",
        "UNKNOWN",
        "PENDING",
        "UNAVAILABLE",
    ]);

    if (
        unconfirmedCodes.has(
            errorCode.trim().toUpperCase(),
        )
    ) {

        return invalidBusinessArgument();
    }

    return Object.freeze({

        order_id: requireBusinessId(
            object.order_id,
        ),

        round: requirePositiveInteger(
            object.round,
        ),

        subtask_id: requireBusinessId(
            object.subtask_id,
        ),

        attempt,

        execution_id: requireBusinessId(
            object.execution_id,
        ),

        error_code: errorCode,
    });
}


/**
 * 证据核验只提交文件摘要，
 * 不向 Fabric 上传文件原始内容。
 */
export function normalizeVerifyEvidenceRequest(
    value: unknown,
): VerifyEvidenceRequest {

    const object = requireExactFields(

        value,

        [
            "order_id",
            "artifact_id",
            "version",
            "sha256",
        ],
    );

    return Object.freeze({

        order_id: requireBusinessId(
            object.order_id,
        ),

        artifact_id: requireBusinessId(
            object.artifact_id,
        ),

        version: requirePositiveInteger(
            object.version,
        ),

        sha256: requireSha256(
            object.sha256,
        ),
    });
}