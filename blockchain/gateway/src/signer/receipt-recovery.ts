import type { FabricConnection } from "../fabric/connection";
import type { GatewayPrincipal } from "../auth/principal";
import type { StoredTransaction } from "../storage/transaction-store";

import { evaluateJson } from "../fabric/evaluate";
import { recoverTransactionStatus } from "../fabric/transaction-status";

import {
    recoverOriginalTransaction,
    type OriginalRecoveryResult,
    type ReceiptLookup,
    type OriginalTransactionLookup,
} from "../business/original-recovery";


export async function recoverStoredReceipt(
    principal: GatewayPrincipal,
    record: StoredTransaction,
    lookupReceipt: ReceiptLookup,
    lookupTransaction: OriginalTransactionLookup,
): Promise<OriginalRecoveryResult | null> {

    // 不允许跨身份恢复回执。
    if (
        record.actor_id !== principal.actor_id ||
        record.msp_id !== principal.msp_id
    ) {
        throw new Error("Receipt recovery identity mismatch");
    }

    // 尚未完成提交确认，不提前解释业务结果。
    if (record.validation_status === "PENDING") {
        return null;
    }

    // 旧记录可能没有业务标识。
    if (record.business_id === null) {
        return null;
    }

    return recoverOriginalTransaction(
        {
            actor_id: record.actor_id,
            msp_id: record.msp_id,
            operation: record.operation,
            business_id: record.business_id,
            request_hash: record.request_hash,
        },
        lookupReceipt,
        lookupTransaction,
    );
}


export async function recoverSignerReceipt(
    principal: GatewayPrincipal,
    connection: FabricConnection,
    record: StoredTransaction,
): Promise<OriginalRecoveryResult | null> {

    return recoverStoredReceipt(
        principal,
        record,

        () => evaluateJson(
            connection,
            "GetRequestReceipt",
            {
                operation: record.operation,
                idempotency_key: record.idempotency_key,
            },
        ),

        txId => recoverTransactionStatus(
            connection,
            txId,
        ),
    );
}