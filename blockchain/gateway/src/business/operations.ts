import {

    EVALUATE_OPERATIONS,

    SUBMIT_OPERATIONS,

    type EvaluateOperation,

    type SubmitOperation,

} from "../fabric/contract";


export interface BusinessWriteDefinition {

    readonly kind: "SUBMIT";

    readonly method: "POST" | "PATCH";

    readonly path: string;

    readonly operation: SubmitOperation;

    readonly business_id_field: string;

    readonly requires_idempotency: true;
}


export interface BusinessQueryDefinition {

    readonly kind: "EVALUATE";

    readonly method: "GET" | "POST";

    readonly path: string;

    readonly operation: EvaluateOperation;

    readonly requires_idempotency: false;
}


export type BusinessOperationDefinition =

    | BusinessWriteDefinition

    | BusinessQueryDefinition;


function write(

    method: BusinessWriteDefinition["method"],

    path: string,

    operation: SubmitOperation,

    businessIdField: string,

): BusinessWriteDefinition {

    return Object.freeze({

        kind: "SUBMIT",

        method,

        path: `/api/v1${path}`,

        operation,

        business_id_field: businessIdField,

        requires_idempotency: true,

    });
}


function query(

    method: BusinessQueryDefinition["method"],

    path: string,

    operation: EvaluateOperation,

): BusinessQueryDefinition {

    return Object.freeze({

        kind: "EVALUATE",

        method,

        path: `/api/v1${path}`,

        operation,

        requires_idempotency: false,

    });
}


/**
 * 七个对外业务写入接口。
 *
 * business_id_field 表示当前 Gateway
 * 交易追踪所采用的业务对象标识。
 *
 * 不代表链码回执一定采用相同字段。
 */

export const BUSINESS_WRITE_DEFINITIONS:
    readonly BusinessWriteDefinition[] = Object.freeze([

    write(

        "POST",

        "/agents",

        SUBMIT_OPERATIONS.REGISTER_AGENT,

        "agent_id",

    ),

    write("POST", "/agents/:agent_id/retire", SUBMIT_OPERATIONS.RETIRE_AGENT, "agent_id"),

    write(

        "PATCH",

        "/agents/:agent_id/price",

        SUBMIT_OPERATIONS.UPDATE_AGENT_PRICE,

        "agent_id",

    ),

    write(

        "POST",

        "/orders",

        SUBMIT_OPERATIONS.CREATE_ORDER_AND_ESCROW,

        "order_id",

    ),

    write(

        "POST",

        "/orders/:order_id/evidence",

        SUBMIT_OPERATIONS.SUBMIT_EVIDENCE,

        "order_id",

    ),

    write(

        "POST",

        "/orders/:order_id/failure",

        SUBMIT_OPERATIONS.RECORD_FAILURE,

        "order_id",

    ),

    write(

        "POST",

        "/orders/:order_id/reviews",

        SUBMIT_OPERATIONS.START_REVIEW,

        "review_id",

    ),

    write(

        "POST",

        "/reviews/:review_id/votes",

        SUBMIT_OPERATIONS.SUBMIT_VOTE,

        "review_id",

    ),

]);


/**
 * 十个对外业务查询接口。
 *
 * POST /evidence/verify 是只读验证，
 * 不属于链上写入操作。
 */

export const BUSINESS_QUERY_DEFINITIONS:
    readonly BusinessQueryDefinition[] = Object.freeze([

    query(

        "GET",

        "/agents/:agent_id",

        EVALUATE_OPERATIONS.GET_AGENT,

    ),

    query(

        "GET",

        "/wallets/:wallet_id",

        EVALUATE_OPERATIONS.GET_WALLET,

    ),

    query(

        "GET",

        "/orders/:order_id",

        EVALUATE_OPERATIONS.GET_ORDER,

    ),

    query(

        "GET",

        "/orders/:order_id/history",

        EVALUATE_OPERATIONS.GET_ORDER_HISTORY,

    ),

    query(

        "GET",

        "/reviews/:review_id",

        EVALUATE_OPERATIONS.GET_REVIEW,

    ),

    query(

        "GET",

        "/orders/:order_id/settlement",

        EVALUATE_OPERATIONS.GET_SETTLEMENT,

    ),

    query(

        "POST",

        "/evidence/verify",

        EVALUATE_OPERATIONS.VERIFY_EVIDENCE,

    ),

    query(

        "GET",

        "/tasks/:task_id/order",

        EVALUATE_OPERATIONS.GET_ORDER_BY_TASK,

    ),

    query(

        "GET",

        "/orders/:order_id/evidence/:artifact_id/:version",

        EVALUATE_OPERATIONS.GET_EVIDENCE,

    ),

    query(

        "GET",

        "/orders/:order_id/failures/:round/:subtask_id/:attempt",

        EVALUATE_OPERATIONS.GET_FAILURE,

    ),

]);


export const BUSINESS_OPERATION_DEFINITIONS:
    readonly BusinessOperationDefinition[] = Object.freeze([

    ...BUSINESS_WRITE_DEFINITIONS,

    ...BUSINESS_QUERY_DEFINITIONS,

]);


export function findBusinessOperation(

    operation: string,

): BusinessOperationDefinition | undefined {

    return BUSINESS_OPERATION_DEFINITIONS.find(

        definition => definition.operation === operation,

    );
}


export function findBusinessWriteOperation(

    operation: string,

): BusinessWriteDefinition | undefined {

    return BUSINESS_WRITE_DEFINITIONS.find(

        definition => definition.operation === operation,

    );
}


export function findBusinessQueryOperation(

    operation: string,

): BusinessQueryDefinition | undefined {

    return BUSINESS_QUERY_DEFINITIONS.find(

        definition => definition.operation === operation,

    );
}