import { Context, Contract, Transaction } from 'fabric-contract-api'

export class TrustAgentContract extends Contract {
  @Transaction(false)
  public async GetCallerMSP(ctx: Context): Promise<string> {
    return ctx.clientIdentity.getMSPID()
  }
}
