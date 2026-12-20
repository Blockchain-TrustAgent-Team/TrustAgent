/**
 * Gateway 请求规范化及摘要计算。
 *
 * 用于本地幂等请求跟踪。
 *
 * 对象键按 ASCII 顺序排列；
 * 数组顺序保持不变；
 * 使用 UTF-8 编码计算 SHA-256。
 */

import { createHash } from "node:crypto";


export class RequestHashError extends Error {

    public readonly code = "INVALID_ARGUMENT";

    public constructor(message: string) {

        super(message);

        this.name = "RequestHashError";
    }
}


function fail(message: string): never {

    throw new RequestHashError(message);
}


/**
 * 递归生成确定性的 JSON 字符串。
 */
function serialize(
    value: unknown,
    depth: number,
): string {

    if (depth > 32) {

        return fail("JSON nesting exceeds limit");
    }

    if (
        value === null ||
        typeof value === "boolean" ||
        typeof value === "string"
    ) {

        return JSON.stringify(value);
    }

    if (typeof value === "number") {

        if (
            !Number.isFinite(value) ||
            (
                Number.isInteger(value) &&
                !Number.isSafeInteger(value)
            )
        ) {

            return fail("Invalid JSON number");
        }

        return JSON.stringify(value);
    }

    if (Array.isArray(value)) {

        const items: string[] = [];

        for (
            let index = 0;
            index < value.length;
            index++
        ) {

            if (
                !Object.prototype.hasOwnProperty.call(
                    value,
                    index,
                )
            ) {

                return fail("Sparse arrays are not allowed");
            }

            items.push(
                serialize(
                    value[index],
                    depth + 1,
                ),
            );
        }

        return `[${items.join(",")}]`;
    }

    if (
        typeof value === "object" &&
        value !== null
    ) {

        const prototype =
            Object.getPrototypeOf(value);

        if (
            prototype !== Object.prototype &&
            prototype !== null
        ) {

            return fail("Only plain JSON objects are allowed");
        }

        const object =
            value as Record<string, unknown>;

        const keys =
            Object.keys(object).sort();

        const entries: string[] = [];

        for (const key of keys) {

            if (
                !/^[\x20-\x7e]+$/.test(key) ||
                key === "__proto__" ||
                key === "constructor" ||
                key === "prototype"
            ) {

                return fail("Invalid JSON object key");
            }

            entries.push(

                JSON.stringify(key) +

                ":" +

                serialize(
                    object[key],
                    depth + 1,
                ),
            );
        }

        return `{${entries.join(",")}}`;
    }

    return fail("Unsupported JSON value");
}


/**
 * 本地幂等请求使用的规范化 JSON。
 */
export function canonicalRequestJson(
    value: unknown,
): string {

    return serialize(value, 0);
}


/**
 * 计算规范化 JSON 的 SHA-256 摘要。
 */
export function hashCanonicalJson(
    value: unknown,
): string {

    return createHash("sha256")

        .update(
            canonicalRequestJson(value),
            "utf8",
        )

        .digest("hex");
}


/**
 * 计算幂等请求的作用域标识。
 *
 * 同一 Actor、MSP、Operation 和 Key
 * 对应唯一持久化记录。
 */
export function hashRequestScope(
    mspId: string,
    actorId: string,
    operation: string,
    idempotencyKey: string,
): string {

    return hashCanonicalJson([

        mspId,

        actorId,

        operation,

        idempotencyKey,
    ]);
}


/**
 * 计算业务请求参数摘要。
 *
 * request_id 不参与计算，
 * 因为 HTTP 重试可能使用新的 request_id。
 */
export function hashRequestPayload(
    payload: Readonly<Record<string, unknown>>,
): string {

    return hashCanonicalJson(payload);
}