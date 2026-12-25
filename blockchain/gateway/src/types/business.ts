import type {
    TransactionState,
} from "./transaction";

import type {
    OriginalRecoveryResult,
} from "../business/original-recovery";


/**
 * 业务对象状态。
 *
 * 这里只定义协议中的状态名称，
 * 不在 Gateway 中实现状态转换规则。
 */

export const ORDER_STATUS = {

    ESCROWED: "ESCROWED",

    REVIEWING: "REVIEWING",

    REVISING: "REVISING",

    SETTLED: "SETTLED",

    REFUNDED: "REFUNDED",

} as const;


export type OrderStatus =
    typeof ORDER_STATUS[keyof typeof ORDER_STATUS];


export const REFUND_REASON = {

    EXECUTION_FAILED: "EXECUTION_FAILED",

    REVIEW_REJECTED: "REVIEW_REJECTED",

} as const;


export type RefundReason =
    typeof REFUND_REASON[keyof typeof REFUND_REASON];


/**
 * 链上业务对象标识符。
 *
 * 具体格式由业务参数校验模块检查。
 */

export type BusinessId = string;

export type AgentId = string;

export type OrderId = string;

export type TaskId = string;

export type ReviewId = string;

export type ArtifactId = string;

export type SubtaskId = string;

export type WalletId = string;

export type ExecutionId = string;


/**
 * SHA-256 小写十六进制摘要。
 */

export type Sha256Digest = string;


/**
 * 虚拟积分使用整数表示。
 *
 * 不允许浮点金额。
 */

export type PointAmount = number;


/**
 * 订单计划中的单个子任务。
 */

export interface OrderPlanItem {

    readonly subtask_id: SubtaskId;

    readonly agent_id: AgentId;

    readonly org_id: string;

    readonly capability: string;

    readonly price: PointAmount;

    readonly dependencies: readonly SubtaskId[];
}


/**
 * 创建订单及托管资金请求。
 *
 * 不包含调用方自行声明的 user_id、
 * role 或 MSP 身份。
 */

export interface CreateOrderRequest {

    readonly order_id: OrderId;

    readonly task_id: TaskId;

    readonly task_revision: number;

    readonly plan_id: string;

    readonly requirements_hash: Sha256Digest;

    readonly plan_hash: Sha256Digest;

    readonly input_hashes: readonly Sha256Digest[];

    readonly items: readonly OrderPlanItem[];

    readonly total_amount: PointAmount;
}


/**
 * Agent 注册请求。
 *
 * org_id 为可选业务字段，
 * 不能代替真实签名身份。
 */

export interface RegisterAgentRequest {

    readonly agent_id: AgentId;

    readonly name: string;

    readonly capabilities: readonly string[];

    readonly price: PointAmount;

    readonly org_id?: string;

    readonly description?: string;

    readonly service_key?: string;
}


export interface UpdateAgentPriceRequest {

    readonly agent_id: AgentId;

    readonly price: PointAmount;

    readonly org_id?: string;
}


/**
 * 执行证据请求。
 *
 * 链上只保存摘要和必要的业务元数据，
 * 不保存实际文件内容。
 */

export interface SubmitEvidenceRequest {

    readonly order_id: OrderId;

    readonly round: number;

    readonly subtask_id: SubtaskId;

    readonly agent_id: AgentId;

    readonly artifact_id: ArtifactId;

    readonly version: number;

    readonly sha256: Sha256Digest;

    readonly kind: string;
}


export interface RecordFailureRequest {

    readonly order_id: OrderId;

    readonly round: number;

    readonly subtask_id: SubtaskId;

    readonly attempt: number;

    readonly execution_id: ExecutionId;

    readonly error_code: string;
}


/**
 * 验收文件清单中的摘要条目。
 */

export interface ArtifactManifestItem {

    readonly artifact_id: ArtifactId;

    readonly version: number;

    readonly sha256: Sha256Digest;
}


export interface StartReviewRequest {

    readonly order_id: OrderId;

    readonly review_id: ReviewId;

    readonly round: number;

    readonly manifest: readonly ArtifactManifestItem[];

    readonly artifact_manifest_hash: Sha256Digest;
}


/**
 * 验收投票请求。
 *
 * decision 的正式枚举值将在业务接口
 * 实现时依据已确认的链码协议进行校验。
 */

export interface SubmitVoteRequest {

    readonly review_id: ReviewId;

    readonly round: number;

    readonly artifact_manifest_hash: Sha256Digest;

    readonly decision: string;

    readonly comment?: string;

    readonly rejected_artifact_ids?: readonly ArtifactId[];

    readonly score?: number;

    readonly report_hash?: Sha256Digest;
}


/**
 * 写入操作与请求类型的对应关系。
 */

export interface BusinessWriteRequestMap {

    RegisterAgent: RegisterAgentRequest;

    UpdateAgentPrice: UpdateAgentPriceRequest;

    RetireAgent: { readonly agent_id: string; readonly org_id?: string };

    CreateOrderAndEscrow: CreateOrderRequest;

    SubmitEvidence: SubmitEvidenceRequest;

    RecordFailure: RecordFailureRequest;

    StartReview: StartReviewRequest;

    SubmitVote: SubmitVoteRequest;
}


export type BusinessWriteOperation =
    keyof BusinessWriteRequestMap;


/**
 * 对外统一交易回执。
 *
 * business_id 与 tx_id 是不同概念。
 *
 * PENDING / UNKNOWN 不代表业务成功，
 * 只有 VALID 表示交易通过 Fabric 验证。
 */

export interface BusinessTransactionReceipt
    extends TransactionState {

    readonly business_id: BusinessId;

    readonly original_receipt?: OriginalRecoveryResult | null;
}


/**
 * Gateway 内部适配过程中保留的交易信息。
 *
 * raw_result 不应直接作为公开响应返回。
 */

export interface BusinessTransactionDetails
    extends BusinessTransactionReceipt {

    readonly operation: BusinessWriteOperation;

    readonly validation_code: number | null;

    readonly raw_result: unknown;
}