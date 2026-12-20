import { LedgerSession } from '../common/ledger'
import { check } from '../common/errors'
import { fields, hash, id, integer, Payload, REQUIRED_KINDS, text } from '../common/validation'
import { ArtifactBinding, Evidence } from '../models/assets'
import { Order } from '../models/order'
import { deliveryKey, executionItem, getDelivery } from './execution'

export async function submitEvidence(s: LedgerSession, p: Payload): Promise<Evidence> {
  fields(p, ['order_id', 'round', 'subtask_id', 'agent_id', 'artifact_id', 'version', 'sha256', 'kind'])
  const order_id = id(p.order_id), subtask_id = id(p.subtask_id), agent_id = id(p.agent_id)
  const artifact_id = id(p.artifact_id), version = integer(p.version, 'version', 1)
  const round = integer(p.round, 'round', 1, 2) as 1 | 2, kind = text(p.kind, 'kind', 64)
  const sha256 = hash(p.sha256)
  const order = await s.must<Order>(`ORDER/${order_id}`)
  const item = executionItem(s, order, subtask_id, round)
  check(agent_id === item.agent_id && REQUIRED_KINDS[item.capability].includes(kind),
    'INVALID_ARGUMENT', '智能体或成果类型与已购项不符')
  const binding = await s.get<ArtifactBinding>(`ARTIFACT/${artifact_id}`)
  const slotKey = `SLOT/${order_id}/${subtask_id}/${kind}`
  const slot = await s.get<{ artifact_id: string }>(slotKey)
  check(!slot || slot.artifact_id === artifact_id, 'CONFLICT', '同一交付类型必须沿用成果 ID')
  if (binding) {
    check(binding.order_id === order_id && binding.subtask_id === subtask_id && binding.kind === kind,
      'CONFLICT', '成果 ID 已绑定其他订单、子任务或类型')
    check(version === binding.latest_version + 1, 'CONFLICT', '成果版本必须连续递增')
  } else check(version === 1, 'CONFLICT', '首次成果版本必须为 1')
  const evidenceKey = `EVIDENCE/${order_id}/${artifact_id}/${version}`
  check(!await s.get(evidenceKey), 'CONFLICT', '成果版本已存在')
  const evidence: Evidence = { order_id, subtask_id, agent_id, artifact_id, version, sha256, kind,
    round, submitter_msp: s.actor.msp, tx_id: s.tx_id, created_at: s.created_at }
  const delivery = await getDelivery(s, order_id, round, subtask_id)
  delivery.artifacts[kind] = { artifact_id, version, sha256 }
  s.put(deliveryKey(order_id, round, subtask_id), delivery)
  s.put(`ARTIFACT/${artifact_id}`, { artifact_id, order_id, subtask_id, kind, latest_version: version })
  s.put(slotKey, { artifact_id })
  s.put(evidenceKey, evidence)
  s.action('EVIDENCE_COMMITTED', evidence, order_id)
  return evidence
}
