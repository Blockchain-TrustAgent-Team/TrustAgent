import {

    GatewayHttpError,

} from "../http/errors";


const BUSINESS_ID_PATTERN =
    /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;


const SHA256_PATTERN =
    /^[a-f0-9]{64}$/;


const DECIMAL_INTEGER_PATTERN =
    /^(0|[1-9][0-9]*)$/;


function invalidArgument(): never {

    throw new GatewayHttpError(

        "INVALID_ARGUMENT",

    );
}


/**
 * 验证业务对象 ID。
 *
 * 保持原始大小写，不执行 trim、
 * 大小写转换或自动修复。
 */

export function requireBusinessId(

    value: unknown,

): string {

    if (

        typeof value !== "string" ||

        !BUSINESS_ID_PATTERN.test(value)

    ) {

        return invalidArgument();
    }

    return value;
}


/**
 * 验证 SHA-256 摘要。
 *
 * 仅接受小写十六进制形式，
 * 不自动转换大写摘要。
 */

export function requireSha256(

    value: unknown,

): string {

    if (

        typeof value !== "string" ||

        !SHA256_PATTERN.test(value)

    ) {

        return invalidArgument();
    }

    return value;
}


/**
 * 验证非负安全整数。
 */

export function requireNonNegativeInteger(

    value: unknown,

): number {

    if (

        typeof value !== "number" ||

        !Number.isSafeInteger(value) ||

        value < 0 ||

        Object.is(value, -0)

    ) {

        return invalidArgument();
    }

    return value;
}


/**
 * 验证正安全整数。
 *
 * 可用于版本、验收轮次、执行次数等。
 */

export function requirePositiveInteger(

    value: unknown,

): number {

    const number = requireNonNegativeInteger(value);

    if (number === 0) {

        return invalidArgument();
    }

    return number;
}


/**
 * 验证整数积分金额。
 *
 * 公共类型允许零，
 * 是否允许零金额由具体业务接口决定。
 */

export function requirePointAmount(

    value: unknown,

): number {

    return requireNonNegativeInteger(value);
}


/**
 * 将 URL 路径中的十进制整数
 * 转换为安全的 JavaScript number。
 *
 * 不接受前导零、科学计数法、
 * 小数、符号或超出安全范围的整数。
 */

export function parseBusinessInteger(

    value: unknown,

): number {

    if (

        typeof value !== "string" ||

        !DECIMAL_INTEGER_PATTERN.test(value)

    ) {

        return invalidArgument();
    }

    return requireNonNegativeInteger(

        Number(value),

    );
}


export function parsePositiveBusinessInteger(

    value: unknown,

): number {

    return requirePositiveInteger(

        parseBusinessInteger(value),

    );
}


/**
 * 验证业务 ID 数组。
 *
 * 不重新排序，不自动去重，
 * 不改变调用方提供的数组顺序。
 */

export function requireBusinessIdArray(

    value: unknown,

): readonly string[] {

    if (!Array.isArray(value)) {

        return invalidArgument();
    }

    const result: string[] = [];

    for (const item of value) {

        result.push(

            requireBusinessId(item),

        );
    }

    return Object.freeze(result);
}


/**
 * 验证 SHA-256 摘要数组。
 *
 * 保持原始顺序。
 */

export function requireSha256Array(

    value: unknown,

): readonly string[] {

    if (!Array.isArray(value)) {

        return invalidArgument();
    }

    const result: string[] = [];

    for (const item of value) {

        result.push(

            requireSha256(item),

        );
    }

    return Object.freeze(result);
}