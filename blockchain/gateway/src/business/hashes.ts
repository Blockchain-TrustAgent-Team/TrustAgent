import {

    createHash,

} from "node:crypto";

import {

    canonicalRequestJson,

} from "../storage/request-hash";

import {

    GatewayHttpError,

} from "../http/errors";

import type {

    ArtifactManifestItem,

    CreateOrderRequest,

    OrderPlanItem,

} from "../types/business";

import {

    requireBusinessId,

    requireBusinessIdArray,

    requirePositiveInteger,

    requirePointAmount,

    requireSha256,

    requireSha256Array,

} from "./identifiers";

import {

    invalidBusinessArgument,

    requireBusinessArray,

    requireBusinessObject,

    requireBusinessText,

    requireBusinessTextArray,

} from "./validation";


/**
 * 参与需求摘要计算的字段。
 */

export interface RequirementsHashInput {

    readonly description: string;

    readonly requirements: readonly string[];
}


/**
 * 参与订单计划摘要计算的字段。
 *
 * 不包含 order_id、plan_hash、
 * user_id、escrow_amount 等字段。
 */

export type PlanHashInput = Pick<

    CreateOrderRequest,

    | "task_id"

    | "task_revision"

    | "plan_id"

    | "input_hashes"

    | "requirements_hash"

    | "items"

    | "total_amount"

>;


/**
 * 复用阶段 05 的确定性 JSON 序列化实现。
 *
 * 业务摘要与本地幂等摘要使用不同输入对象。
 */

function assertBusinessNumbers(
    value: unknown,
    depth = 0,
): void {

    if (depth > 32) {

        return invalidBusinessArgument();
    }

    if (typeof value === "number") {

        if (
            !Number.isSafeInteger(value) ||
            Object.is(value, -0)
        ) {

            return invalidBusinessArgument();
        }

        return;
    }

    if (Array.isArray(value)) {

        for (const item of value) {

            assertBusinessNumbers(
                item,
                depth + 1,
            );
        }

        return;
    }

    if (
        typeof value === "object" &&
        value !== null
    ) {

        for (const item of Object.values(value)) {

            assertBusinessNumbers(
                item,
                depth + 1,
            );
        }
    }
}


export function canonicalBusinessJson(

    value: unknown,

): string {

    try {

        assertBusinessNumbers(value);

        return canonicalRequestJson(value);

    } catch (cause) {

        throw new GatewayHttpError(

            "INVALID_ARGUMENT",

            null,

            cause,
        );
    }
}


/**
 * 对规范 JSON 的 UTF-8 字节计算 SHA-256。
 */

export function hashBusinessJson(

    value: unknown,

): string {

    return createHash("sha256")

        .update(
            canonicalBusinessJson(value),
            "utf8",
        )

        .digest("hex");
}


/**
 * 对文件原始字节计算 SHA-256。
 *
 * 不进行文本解码、换行转换或 JSON 解析。
 */

export function hashArtifactBytes(

    value: Uint8Array,

): string {

    if (!(value instanceof Uint8Array)) {

        return invalidBusinessArgument();
    }

    return createHash("sha256")

        .update(value)

        .digest("hex");
}


/**
 * 需求摘要仅选取 description 和 requirements。
 */

export function projectRequirementsHashInput(

    value: unknown,

): RequirementsHashInput {

    const object =
        requireBusinessObject(value);

    return Object.freeze({

        description: requireBusinessText(

            object.description,

            true,
        ),

        requirements: requireBusinessTextArray(

            object.requirements,

            true,
        ),
    });
}


export function computeRequirementsHash(

    value: unknown,

): string {

    return hashBusinessJson(

        projectRequirementsHashInput(value),
    );
}


/**
 * 选取计划子任务中参与哈希计算的字段。
 *
 * 不修改子任务及依赖顺序。
 */

export function projectOrderPlanItem(

    value: unknown,

): OrderPlanItem {

    const object =
        requireBusinessObject(value);

    return Object.freeze({

        subtask_id: requireBusinessId(
            object.subtask_id,
        ),

        agent_id: requireBusinessId(
            object.agent_id,
        ),

        org_id: requireBusinessId(
            object.org_id,
        ),

        capability: requireBusinessText(
            object.capability,
        ),

        price: requirePointAmount(
            object.price,
        ),

        dependencies: requireBusinessIdArray(
            object.dependencies,
        ),
    });
}


/**
 * 计划摘要使用锁定的七个字段。
 */

export function projectPlanHashInput(

    value: unknown,

): PlanHashInput {

    const object =
        requireBusinessObject(value);

    const items = requireBusinessArray(

        object.items,

    ).map(projectOrderPlanItem);

    return Object.freeze({

        task_id: requireBusinessId(
            object.task_id,
        ),

        task_revision: requirePositiveInteger(
            object.task_revision,
        ),

        plan_id: requireBusinessId(
            object.plan_id,
        ),

        input_hashes: requireSha256Array(
            object.input_hashes,
        ),

        requirements_hash: requireSha256(
            object.requirements_hash,
        ),

        items: Object.freeze(items),

        total_amount: requirePointAmount(
            object.total_amount,
        ),
    });
}


export function computePlanHash(

    value: unknown,

): string {

    return hashBusinessJson(

        projectPlanHashInput(value),
    );
}


/**
 * ASCII 字符串比较。
 *
 * 不使用 localeCompare，避免区域设置影响顺序。
 */

function compareAscii(

    left: string,

    right: string,

): number {

    if (left < right) {

        return -1;
    }

    if (left > right) {

        return 1;
    }

    return 0;
}


/**
 * 选取验收清单的三个摘要字段。
 */

export function projectManifestItem(

    value: unknown,

): ArtifactManifestItem {

    const object =
        requireBusinessObject(value);

    return Object.freeze({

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


/**
 * 验收清单按照 ASCII ID、版本数值排序。
 *
 * 当前清单中，同一 artifact_id 只能出现一次。
 */

export function normalizeArtifactManifest(

    value: unknown,

): readonly ArtifactManifestItem[] {

    const items = requireBusinessArray(

        value,

    ).map(projectManifestItem);

    const seen = new Set<string>();

    for (const item of items) {

        if (seen.has(item.artifact_id)) {

            return invalidBusinessArgument();
        }

        seen.add(item.artifact_id);
    }

    items.sort((left, right) => {

        const byId = compareAscii(

            left.artifact_id,

            right.artifact_id,
        );

        if (byId !== 0) {

            return byId;
        }

        return left.version - right.version;
    });

    return Object.freeze(items);
}


/**
 * 直接对清单数组计算摘要。
 *
 * 不额外包裹 manifest 对象。
 */

export function computeArtifactManifestHash(

    value: unknown,

): string {

    return hashBusinessJson(

        normalizeArtifactManifest(value),
    );
}