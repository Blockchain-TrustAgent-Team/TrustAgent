import type { ServerResponse } from "node:http";

import type {
    BusinessHttpTransactionResponse,
} from "../business/transaction-response";

import { sendJson } from "./response";


/**
 * 发送业务交易回执。
 *
 * 复用统一 HTTP 响应模块，
 * 保留 INVALID 状态下的完整交易信息。
 */
export function sendBusinessTransactionResponse(
    response: ServerResponse,
    requestId: string,
    result: BusinessHttpTransactionResponse,
): void {

    sendJson(
        response,
        result.http_status,
        {
            code: result.code,
            message: result.message,
            data: result.data,
            request_id: requestId,
        },
        requestId,
    );
}