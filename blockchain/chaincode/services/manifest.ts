import { check } from '../common/errors'
import { ORGANIZATIONS } from '../common/identity'
import { digest } from '../common/json'
import { LedgerSession } from '../common/ledger'
import { array, fields, hash, id, integer, object, REQUIRED_KINDS, unique } from '../common/validation'
import { ArtifactBinding, Evidence, ManifestItem, RejectionVote, ReviewSnapshot } from '../models/assets'
import { Order } from '../models/order'
import { getDelivery } from './execution'

export interface ValidatedManifest {
  manifest: ManifestItem[]
  artifact_manifest_hash: string
  evidence: Evidence[]
}
export function normalizeManifest(value: unknown): ManifestItem[] {
  const manifest = array(value, 'manifest', 1, 200).map(value => {
    const p = object(value)
    fields(p, ['artifact_id', 'version', 'sha256'])
    return { artifact_id: id(p.artifact_id), version: integer(p.version, 'version', 1), sha256: hash(p.sha256) }
  })
  unique(manifest.map(e => e.artifact_id), 'manifest.artifact_id')
  return manifest.sort((a, b) => a.artifact_id < b.artifact_id ? -1 : a.artifact_id > b.artifact_id ? 1 : a.version - b.version)
}
function sameVersion(a: ManifestItem | undefined, b: ManifestItem): boolean {
  return !!a && a.artifact_id === b.artifact_id && a.version === b.version && a.sha256 === b.sha256
}

// 由 07 的 StartReview 在同一 LedgerSession 中调用；本函数只校验，不开启验收或计票。
export async function validateManifest(s: LedgerSession, order: Order, value: unknown, expectedHash: string): Promise<ValidatedManifest> {
  check((order.current_round === 1 && order.status === 'ESCROWED')
    || (order.current_round === 2 && order.status === 'REVISING'), 'INVALID_STATE', '当前不能开启验收')
  check(order.escrow_amount === order.total_amount, 'INVALID_STATE', '订单托管不完整')
  const manifest = normalizeManifest(value), artifact_manifest_hash = digest(manifest)
  check(artifact_manifest_hash === hash(expectedHash), 'HASH_MISMATCH', '成果清单摘要不符')
  let previous: ManifestItem[] = []
  if (order.current_round === 2) {
    const review = await s.must<ReviewSnapshot>(`REVIEW/${order.order_id}/1`)
    check(review.order_id === order.order_id && review.round === 1 && review.status === 'REJECTED',
      'INVALID_STATE', '首轮验收尚未拒绝')
    previous = normalizeManifest(review.manifest)
    check(digest(previous) === review.artifact_manifest_hash, 'INTEGRATION_ERROR', '首轮清单摘要不一致')
    check(order.redo_subtask_ids.length > 0 && new Set(order.redo_subtask_ids).size === order.redo_subtask_ids.length
      && order.redo_subtask_ids.every(id => order.items.some(i => i.subtask_id === id)),
    'INTEGRATION_ERROR', '重做范围无效')
  }
  const expectedSlots = order.items.flatMap(i => REQUIRED_KINDS[i.capability].map(k => `${i.subtask_id}/${k}`))
  check(manifest.length === expectedSlots.length, 'INVALID_ARGUMENT', '必交成果数量不符')
  const seen = new Set<string>(), evidence: Evidence[] = []
  for (const entry of manifest) {
    const record = await s.must<Evidence>(`EVIDENCE/${order.order_id}/${entry.artifact_id}/${entry.version}`)
    const item = order.items.find(i => i.subtask_id === record.subtask_id)
    check(item && record.order_id === order.order_id && item.agent_id === record.agent_id
      && ORGANIZATIONS[record.submitter_msp] === item.org_id && sameVersion(record, entry),
    'INVALID_ARGUMENT', '清单与存证的订单、组织、智能体或摘要不符')
    const slot = `${record.subtask_id}/${record.kind}`
    check(expectedSlots.includes(slot) && !seen.has(slot), 'INVALID_ARGUMENT', '清单包含未购项或重复交付类型')
    seen.add(slot)
    const binding = await s.must<ArtifactBinding>(`ARTIFACT/${entry.artifact_id}`)
    check(binding.order_id === order.order_id && binding.subtask_id === item.subtask_id && binding.kind === record.kind,
      'INVALID_ARGUMENT', '成果归属索引不一致')
    if (order.current_round === 1 || order.redo_subtask_ids.includes(item.subtask_id)) {
      const delivery = await getDelivery(s, order.order_id, order.current_round, item.subtask_id)
      check(record.round === order.current_round && binding.latest_version === entry.version
        && sameVersion(delivery.artifacts[record.kind], entry), 'INVALID_ARGUMENT', '必须引用当前轮最新交付')
      if (order.current_round === 2) {
        const old = previous.find(e => e.artifact_id === entry.artifact_id)
        check(old && entry.version > old.version, 'INVALID_ARGUMENT', '重做成果必须沿用 ID 并升级版本')
      }
    } else {
      check(sameVersion(previous.find(e => e.artifact_id === entry.artifact_id), entry),
        'INVALID_ARGUMENT', '未重做成果必须精确复用第一轮版本')
    }
    evidence.push(record)
  }
  check(expectedSlots.every(slot => seen.has(slot)), 'INVALID_ARGUMENT', '缺少必交成果')
  return { manifest, artifact_manifest_hash, evidence }
}

// evidence 必须来自已经验证并锁定的清单；多数判定和轮次变更属于 07。
export function computeRedoSubtasks(order: Order, evidence: Evidence[], votes: RejectionVote[]): string[] {
  const rejected = votes.filter(v => v.decision === 'REJECT')
  check(rejected.length > 0, 'INVALID_ARGUMENT', '没有反对票')
  const affected = new Set<string>()
  for (const vote of rejected) {
    for (const artifact_id of vote.rejected_artifact_ids ?? []) {
      const artifact = evidence.find(e => e.artifact_id === artifact_id)
      check(artifact && artifact.order_id === order.order_id
        && order.items.some(i => i.subtask_id === artifact.subtask_id), 'INVALID_ARGUMENT', '反对票引用清单外成果')
      affected.add(artifact.subtask_id)
    }
  }
  if (!affected.size) return order.items.map(i => i.subtask_id)
  let changed = true
  while (changed) {
    changed = false
    for (const item of order.items) {
      if (!affected.has(item.subtask_id) && item.dependencies.some(d => affected.has(d))) {
        affected.add(item.subtask_id)
        changed = true
      }
    }
  }
  return order.items.filter(i => affected.has(i.subtask_id)).map(i => i.subtask_id)
}
