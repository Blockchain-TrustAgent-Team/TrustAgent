import {
    GatewayHttpError,
} from "../http/errors";


export type BusinessObject =
    Record<string, unknown>;


export function invalidBusinessArgument(): never {

    throw new GatewayHttpError(
        "INVALID_ARGUMENT",
    );
}


/**
 * 只允许普通 JSON 对象。
 */

export function requireBusinessObject(
    value: unknown,
): BusinessObject {

    if (
        value === null ||
        typeof value !== "object" ||
        Array.isArray(value)
    ) {

        return invalidBusinessArgument();
    }

    const prototype =
        Object.getPrototypeOf(value);

    if (
        prototype !== Object.prototype &&
        prototype !== null
    ) {

        return invalidBusinessArgument();
    }

    const result = value as BusinessObject;

    for (const key of Object.keys(result)) {

        if (
            key === "__proto__" ||
            key === "constructor" ||
            key === "prototype"
        ) {

            return invalidBusinessArgument();
        }
    }

    return result;
}


/**
 * 检查必填字段及允许字段。
 *
 * 不允许静默丢弃未知请求字段。
 */

export function requireExactFields(

    value: unknown,

    required: readonly string[],

    optional: readonly string[] = [],

): BusinessObject {

    const object =
        requireBusinessObject(value);

    const allowed = new Set([
        ...required,
        ...optional,
    ]);

    for (const key of Object.keys(object)) {

        if (!allowed.has(key)) {

            return invalidBusinessArgument();
        }
    }

    for (const key of required) {

        if (
            !Object.prototype.hasOwnProperty.call(
                object,
                key,
            )
        ) {

            return invalidBusinessArgument();
        }
    }

    return object;
}


/**
 * 保留原始文本，不执行 trim 或 Unicode 规范化。
 */

export function requireBusinessText(

    value: unknown,

    allowEmpty = false,

): string {

    if (typeof value !== "string") {

        return invalidBusinessArgument();
    }

    if (
        !allowEmpty &&
        value.trim().length === 0
    ) {

        return invalidBusinessArgument();
    }

    return value;
}


/**
 * 验证数组结构，不允许稀疏数组。
 */

export function requireBusinessArray(

    value: unknown,

): readonly unknown[] {

    if (!Array.isArray(value)) {

        return invalidBusinessArgument();
    }

    for (let i = 0; i < value.length; i++) {

        if (
            !Object.prototype.hasOwnProperty.call(
                value,
                i,
            )
        ) {

            return invalidBusinessArgument();
        }
    }

    return value;
}


/**
 * 文本数组保持原始顺序。
 */

export function requireBusinessTextArray(

    value: unknown,

    allowEmptyItems = false,

): readonly string[] {

    const array =
        requireBusinessArray(value);

    return Object.freeze(

        array.map(item =>
            requireBusinessText(
                item,
                allowEmptyItems,
            ),
        ),
    );
}


/**
 * 校验数组中不存在重复字符串。
 *
 * 不自动去重。
 */

export function requireUniqueStrings(

    values: readonly string[],

): readonly string[] {

    if (
        new Set(values).size !== values.length
    ) {

        return invalidBusinessArgument();
    }

    return values;
}