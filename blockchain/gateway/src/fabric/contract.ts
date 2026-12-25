/**
 * TrustAgent 链码操作名称及分类。
 *
 * 业务操作名称依据当前团队接口约定。
 * 当前已部署的基础链码仅实现 GetCallerMSP。
 * 其余操作将在 06、07 合约集成后启用。
 */

export const EVALUATE_OPERATIONS = Object.freeze({

    GET_CALLER_MSP: "GetCallerMSP",

    GET_AGENT: "GetAgent",

    GET_WALLET: "GetWallet",

    GET_ORDER: "GetOrder",

    GET_ORDER_HISTORY: "GetOrderHistory",

    GET_REVIEW: "GetReview",

    GET_SETTLEMENT: "GetSettlement",

    VERIFY_EVIDENCE: "VerifyEvidence",

    GET_ORDER_BY_TASK: "GetOrderByTask",

    GET_EVIDENCE: "GetEvidence",

    GET_FAILURE: "GetFailure",

    GET_REQUEST_RECEIPT: "GetRequestReceipt",

} as const);


export const SUBMIT_OPERATIONS = Object.freeze({

    REGISTER_AGENT: "RegisterAgent",

    UPDATE_AGENT_PRICE: "UpdateAgentPrice",

    RETIRE_AGENT: "RetireAgent",

    CREATE_ORDER_AND_ESCROW: "CreateOrderAndEscrow",

    SUBMIT_EVIDENCE: "SubmitEvidence",

    RECORD_FAILURE: "RecordFailure",

    START_REVIEW: "StartReview",

    SUBMIT_VOTE: "SubmitVote",

} as const);


export type EvaluateOperation =
    typeof EVALUATE_OPERATIONS[
        keyof typeof EVALUATE_OPERATIONS
    ];


export type SubmitOperation =
    typeof SUBMIT_OPERATIONS[
        keyof typeof SUBMIT_OPERATIONS
    ];


const evaluateOperationSet: ReadonlySet<string> =
    new Set(Object.values(EVALUATE_OPERATIONS));


const submitOperationSet: ReadonlySet<string> =
    new Set(Object.values(SUBMIT_OPERATIONS));


/**
 * 判断操作是否属于已声明的查询操作。
 */
export function isEvaluateOperation(
    operation: string,
): operation is EvaluateOperation {

    return evaluateOperationSet.has(operation);
}


/**
 * 判断操作是否属于已声明的写操作。
 */
export function isSubmitOperation(
    operation: string,
): operation is SubmitOperation {

    return submitOperationSet.has(operation);
}