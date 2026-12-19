import type {

    BusinessWriteOperation,

} from "../types/business";

import {

    parseBusinessReceipt,

} from "./receipts";

import {

    toBusinessHttpResponse,

    type BusinessHttpTransactionResponse,

} from "./transaction-response";


/**
 * 业务写入操作的最小执行接口。
 *
 * 后续由 HTTP Context 对接真实签名服务。
 * 测试时可以注入模拟签名服务。
 */

export type BusinessSubmitExecutor = (

    operation: BusinessWriteOperation,

    payload: Readonly<Record<string, unknown>>,

) => Promise<unknown>;


/**
 * 统一业务写入处理。
 *
 * 每次调用只执行一次提交操作。
 * 不自动重试，不自动更换幂等键。
 */

export async function executeBusinessWrite(

    operation: BusinessWriteOperation,

    payload: Readonly<Record<string, unknown>>,

    submit: BusinessSubmitExecutor,

): Promise<BusinessHttpTransactionResponse> {

    const response = await submit(

        operation,

        payload,
    );

    const details = parseBusinessReceipt(

        operation,

        payload,

        response,
    );

    return toBusinessHttpResponse(details);
}