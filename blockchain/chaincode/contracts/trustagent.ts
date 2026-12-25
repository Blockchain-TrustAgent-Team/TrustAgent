import { Context, Contract, Transaction } from 'fabric-contract-api'
import { FinancePort } from '../ports/finance'
import { ReviewPort } from '../ports/review'
import { finance } from '../services/finance'
import { startReview } from '../services/review-start'
import { submitVote } from '../services/review-submit'
import { writeTransaction } from '../services/transactions'
import { queryTransaction } from '../services/queries'

export class TrustAgentContract extends Contract {
  constructor(private readonly funds: FinancePort = finance,
    private readonly reviews: ReviewPort = { startReview, submitVote }) { super('TrustAgentContract') }

  @Transaction(false)
  public async GetCallerMSP(ctx: Context): Promise<string> {
    return ctx.clientIdentity.getMSPID()
  }

  @Transaction()
  public async InitializeFinance(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'InitializeFinance', payload_json, idempotency_key, this.funds, this.reviews)
  }

  @Transaction()
  public async RegisterAgent(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'RegisterAgent', payload_json, idempotency_key, this.funds)
  }

  @Transaction()
  public async RetireAgent(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'RetireAgent', payload_json, idempotency_key, this.funds)
  }

  @Transaction()
  public async UpdateAgentPrice(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'UpdateAgentPrice', payload_json, idempotency_key, this.funds)
  }

  @Transaction()
  public async CreateOrderAndEscrow(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'CreateOrderAndEscrow', payload_json, idempotency_key, this.funds)
  }

  @Transaction()
  public async SubmitEvidence(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'SubmitEvidence', payload_json, idempotency_key, this.funds)
  }

  @Transaction()
  public async RecordFailure(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'RecordFailure', payload_json, idempotency_key, this.funds)
  }

  @Transaction()
  public async StartReview(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'StartReview', payload_json, idempotency_key, this.funds, this.reviews)
  }

  @Transaction()
  public async SubmitVote(ctx: Context, payload_json: string, idempotency_key: string): Promise<string> {
    return writeTransaction(ctx, 'SubmitVote', payload_json, idempotency_key, this.funds, this.reviews)
  }

  @Transaction(false)
  public async GetReview(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetReview', query_json)
  }

  @Transaction(false)
  public async GetSettlement(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetSettlement', query_json)
  }

  @Transaction(false)
  public async GetWallet(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetWallet', query_json)
  }

  @Transaction(false)
  public async GetAgent(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetAgent', query_json)
  }

  @Transaction(false)
  public async GetOrder(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetOrder', query_json)
  }

  @Transaction(false)
  public async GetOrderByTask(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetOrderByTask', query_json)
  }

  @Transaction(false)
  public async GetEvidence(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetEvidence', query_json)
  }

  @Transaction(false)
  public async VerifyEvidence(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'VerifyEvidence', query_json)
  }

  @Transaction(false)
  public async GetFailure(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetFailure', query_json)
  }

  @Transaction(false)
  public async GetRequestReceipt(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetRequestReceipt', query_json)
  }

  @Transaction(false)
  public async GetOrderHistory(ctx: Context, query_json: string): Promise<string> {
    return queryTransaction(ctx, 'GetOrderHistory', query_json)
  }
}
