import type {

    CreateOrderRequest,

    StartReviewRequest,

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

    computeArtifactManifestHash,

    computePlanHash,

    normalizeArtifactManifest,

    projectPlanHashInput,

} from "./hashes";

import {

    requireBusinessArray,

    requireExactFields,

} from "./validation";


const ORDER_FIELDS = Object.freeze([

    "order_id",

    "task_id",

    "task_revision",

    "plan_id",

    "requirements_hash",

    "plan_hash",

    "input_hashes",

    "items",

    "total_amount",
]);


const PLAN_ITEM_FIELDS = Object.freeze([

    "subtask_id",

    "agent_id",

    "org_id",

    "capability",

    "price",

    "dependencies",
]);


const REVIEW_FIELDS = Object.freeze([

    "order_id",

    "review_id",

    "round",

    "manifest",

    "artifact_manifest_hash",
]);


const MANIFEST_ITEM_FIELDS = Object.freeze([

    "artifact_id",

    "version",

    "sha256",
]);


function hashMismatch(): never {

    throw new GatewayHttpError(

        "UNPROCESSABLE_ENTITY",
    );
}


/**
 * 规范化创建订单请求。
 *
 * 不重新报价，不修改金额，
 * 不自动替换调用方提供的 plan_hash。
 */

export function normalizeCreateOrderRequest(

    value: unknown,

): CreateOrderRequest {

    const object = requireExactFields(

        value,

        ORDER_FIELDS,
    );

    for (
        const item of requireBusinessArray(
            object.items,
        )
    ) {

        requireExactFields(

            item,

            PLAN_ITEM_FIELDS,
        );
    }

    const orderId = requireBusinessId(

        object.order_id,
    );

    const providedHash = requireSha256(

        object.plan_hash,
    );

    const plan = projectPlanHashInput(

        object,
    );

    const computedHash = computePlanHash(

        plan,
    );

    if (providedHash !== computedHash) {

        return hashMismatch();
    }

    return Object.freeze({

        order_id: orderId,

        ...plan,

        plan_hash: providedHash,
    });
}


/**
 * 规范化开始验收请求。
 *
 * 仅按协议要求排序清单，
 * 不修改成果 ID、版本或摘要。
 */

export function normalizeStartReviewRequest(

    value: unknown,

): StartReviewRequest {

    const object = requireExactFields(

        value,

        REVIEW_FIELDS,
    );

    for (
        const item of requireBusinessArray(
            object.manifest,
        )
    ) {

        requireExactFields(

            item,

            MANIFEST_ITEM_FIELDS,
        );
    }

    const orderId = requireBusinessId(

        object.order_id,
    );

    const reviewId = requireBusinessId(

        object.review_id,
    );

    const round = requirePositiveInteger(

        object.round,
    );

    const providedHash = requireSha256(

        object.artifact_manifest_hash,
    );

    const manifest = normalizeArtifactManifest(

        object.manifest,
    );

    const computedHash =
        computeArtifactManifestHash(manifest);

    if (providedHash !== computedHash) {

        return hashMismatch();
    }

    return Object.freeze({

        order_id: orderId,

        review_id: reviewId,

        round,

        manifest,

        artifact_manifest_hash: providedHash,
    });
}