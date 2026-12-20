export type VoteRole = 'CLIENT' | 'AI_REVIEWER' | 'SUPERVISOR'
export type VoteDecision = 'APPROVE' | 'REJECT'
export type ReviewStatus = 'OPEN' | 'DISPUTED' | 'APPROVED' | 'REJECTED'
export type ReviewAction = 'NONE' | 'SETTLE' | 'REVISE' | 'REFUND'

export interface CountedVote {
  round: 1 | 2
  voter_id: string
  role: VoteRole
  decision: VoteDecision
}

export interface VoteOutcome {
  status: ReviewStatus
  action: ReviewAction
}

/** 票据须已核验签名身份，并按实际提交顺序传入。 */
export function evaluateVotes(round: 1 | 2, votes: readonly CountedVote[]): VoteOutcome {
  if (round !== 1 && round !== 2) throw new Error('invalid review round')
  const byRole = new Map<VoteRole, CountedVote>()
  const voters = new Set<string>()
  for (const vote of votes) {
    if (vote.round !== round) throw new Error('vote belongs to another round')
    if (!['CLIENT', 'AI_REVIEWER', 'SUPERVISOR'].includes(vote.role)) throw new Error('invalid vote role')
    if (vote.decision !== 'APPROVE' && vote.decision !== 'REJECT') throw new Error('invalid decision')
    if (!vote.voter_id || voters.has(vote.voter_id) || byRole.has(vote.role)) {
      throw new Error('duplicate or missing voter identity')
    }
    if (vote.role === 'SUPERVISOR') {
      const client = byRole.get('CLIENT'), ai = byRole.get('AI_REVIEWER')
      if (!client || !ai || client.decision === ai.decision) {
        throw new Error('supervisor vote requires a prior disagreement')
      }
    }
    voters.add(vote.voter_id)
    byRole.set(vote.role, vote)
  }

  const client = byRole.get('CLIENT')
  const ai = byRole.get('AI_REVIEWER')
  const supervisor = byRole.get('SUPERVISOR')
  if (supervisor && (!client || !ai || client.decision === ai.decision)) {
    throw new Error('supervisor vote requires a disagreement')
  }
  if (!client || !ai) return { status: 'OPEN', action: 'NONE' }
  if (client.decision !== ai.decision && !supervisor) return { status: 'DISPUTED', action: 'NONE' }

  const approvals = [client, ai, supervisor].filter(v => v?.decision === 'APPROVE').length
  if (approvals >= 2) return { status: 'APPROVED', action: 'SETTLE' }
  return round === 1
    ? { status: 'REJECTED', action: 'REVISE' }
    : { status: 'REJECTED', action: 'REFUND' }
}
