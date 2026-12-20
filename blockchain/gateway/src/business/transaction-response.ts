import type {

    BusinessTransactionDetails,

    BusinessTransactionReceipt,

} from "../types/business";

import {
    parseOriginalRecoveryResult,
} from "./receipt-response";


export interface BusinessHttpTransactionResponse {

    readonly http_status: 200 | 202 | 409;

    readonly code: number;

    readonly message: string;

    readonly data: BusinessTransactionReceipt;
}


/**
 * 对外只公开经过校验的交易回执字段。
 *
 * 原始业务交易与本次提交交易分别返回。
 * 不暴露内部异常、背书内容或证书信息。
 */

export function toPublicBusinessReceipt(

    details: BusinessTransactionDetails,

): BusinessTransactionReceipt {

    const originalReceipt =
        parseOriginalRecoveryResult(

            details.business_id,

            details.original_receipt,
        );

    return Object.freeze({

        business_id: details.business_id,

        tx_id: details.tx_id,

        validation_status: details.validation_status,

        block_number: details.block_number,

        ...(originalReceipt === null
            ? {}
            : {
                original_receipt: originalReceipt,
            }),
    });
}


/**
 * Fabric 交易状态与 HTTP 响应状态映射。
 *
 * PENDING / UNKNOWN 的 code=0
 * 不代表链上业务已经成功。
 *
 * INVALID 暂时保留 HTTP 409，
 * 等待 Backend 接口协议统一确认。
 */

export function toBusinessHttpResponse(

    details: BusinessTransactionDetails,

): BusinessHttpTransactionResponse {

    const data =
        toPublicBusinessReceipt(details);

    switch (details.validation_status) {

        case "VALID":

            return Object.freeze({

                http_status: 200,

                code: 0,

                message: "Transaction validated",

                data,
            });

        case "PENDING":

            return Object.freeze({

                http_status: 202,

                code: 0,

                message: "Transaction pending",

                data,
            });

        case "UNKNOWN":

            return Object.freeze({

                http_status: 202,

                code: 0,

                message: "Transaction status unknown",

                data,
            });

        case "INVALID":

            return Object.freeze({

                http_status: 409,

                code: 4009,

                message: "Transaction invalid",

                data,
            });
    }
}