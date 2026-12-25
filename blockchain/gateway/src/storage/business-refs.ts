import type { SubmitOperation } from "../fabric/contract";

export type BusinessRefs = Readonly<
    Record<string, string | number>
>;

const REFERENCE_FIELDS: Readonly<
    Record<SubmitOperation, readonly string[]>
> = Object.freeze({
    RegisterAgent: [
        "agent_id",
    ],
    RetireAgent: ["agent_id"],
    UpdateAgentPrice: [
        "agent_id",
    ],
    CreateOrderAndEscrow: [
        "order_id",
        "task_id",
        "plan_id",
        "task_revision",
    ],
    SubmitEvidence: [
        "order_id",
        "artifact_id",
        "version",
        "round",
        "subtask_id",
        "agent_id",
    ],
    RecordFailure: [
        "order_id",
        "execution_id",
        "round",
        "subtask_id",
        "attempt",
    ],
    StartReview: [
        "order_id",
        "review_id",
        "round",
    ],
    SubmitVote: [
        "review_id",
        "round",
    ],
});

const INTEGER_FIELDS = new Set([
    "task_revision",
    "version",
    "round",
    "attempt",
]);

function validateReference(
    field: string,
    value: unknown,
): string | number {

    if (INTEGER_FIELDS.has(field)) {

        if (
            typeof value !== "number" ||
            !Number.isSafeInteger(value) ||
            value <= 0
        ) {
            throw new Error(
                `Invalid business reference: ${field}`,
            );
        }

        return value;
    }

    if (
        typeof value !== "string" ||
        !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/.test(value)
    ) {
        throw new Error(
            `Invalid business reference: ${field}`,
        );
    }

    return value;
}

/**
 * 仅提取预先声明的业务关联字段。
 * 不保存完整请求载荷。
 */
export function extractBusinessRefs(
    operation: SubmitOperation,
    payload: Readonly<Record<string, unknown>>,
): BusinessRefs {

    const fields = REFERENCE_FIELDS[operation];

    if (!fields) {
        throw new Error("Unsupported business operation");
    }

    const result: Record<string, string | number> = {};

    for (const field of fields) {

        if (!Object.hasOwn(payload, field)) {
            throw new Error(
                `Missing business reference: ${field}`,
            );
        }

        result[field] = validateReference(
            field,
            payload[field],
        );
    }

    return Object.freeze(result);
}

/**
 * 验证已经持久化的关联字段。
 *
 * undefined 表示旧版记录没有保存关联字段，
 * 不能据此推测原始请求内容。
 */
export function validateStoredBusinessRefs(
    operation: SubmitOperation,
    value: unknown,
): BusinessRefs | undefined {

    if (value === undefined) {
        return undefined;
    }

    if (
        typeof value !== "object" ||
        value === null ||
        Array.isArray(value)
    ) {
        throw new Error("Invalid stored business references");
    }

    const object = value as Record<string, unknown>;
    const fields = REFERENCE_FIELDS[operation];

    if (
        !fields ||
        Object.keys(object).length !== fields.length ||
        Object.keys(object).some(
            field => !fields.includes(field),
        )
    ) {
        throw new Error("Unexpected stored business references");
    }

    return extractBusinessRefs(operation, object);
}

/**
 * 原有 business_id 继续作为内部追踪主标识。
 */
export function primaryBusinessReference(
    operation: SubmitOperation,
    refs: BusinessRefs,
): string {

    let field: string;

    switch (operation) {

        case "RegisterAgent":
        case "UpdateAgentPrice":
        case "RetireAgent":
            field = "agent_id";
            break;

        case "CreateOrderAndEscrow":
        case "SubmitEvidence":
        case "RecordFailure":
            field = "order_id";
            break;

        case "StartReview":
        case "SubmitVote":
            field = "review_id";
            break;
    }

    const value = refs[field];

    if (typeof value !== "string") {
        throw new Error("Missing primary business reference");
    }

    return value;
}