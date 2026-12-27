"""本地文件与已购子任务的关联。所有写操作均复用平台事务。"""
from sqlalchemy import and_, or_, select

from backend.app.core.wiring import transaction
from backend.app.domain.common import Actor, Error, digest, new_id
from backend.app.integrations import storage
from backend.app.integrations.access import Grant
from backend.app.models import Artifact, BlockchainTransaction, Execution, File, Order, Review, Subtask, Task, TaskPlan
from backend.app.services.tasks import owned_task
from backend.app.services.review_access import authorize as review_access, supervisor_history_scope


def denied():
    raise Error(403, "无权访问该任务或文件", 7003)


def active_child(db, grant):
    child = db.get(Execution, grant.resource)
    if not child or child.status != "RUNNING" or not child.parent_execution_id:
        denied()
    order = db.get(Order, child.order_id)
    if order.status != ("ESCROWED" if child.round == 1 else "REVISING"):
        denied()
    sub = db.get(Subtask, child.subtask_id)
    if not sub or sub.plan_id != order.plan_id or sub.agent_id != child.agent_id:
        denied()
    return child, order, sub


def authorize(db, identity, file):
    if isinstance(identity, Actor):
        if identity.role == "CLIENT" and file.owner_id == identity.user_id:
            return
        if identity.role == "SUPERVISOR" and identity.org_id == "ORG-004" and file.task_id:
            reviews = db.scalars(select(Review).join(Order).where(
                Order.task_id == file.task_id, supervisor_history_scope(identity)))
            item = db.scalar(select(Artifact).filter_by(file_id=file.file_id))
            for review in reviews:
                if review.ai_report_file_id == file.file_id or (item and any(
                    a["artifact_id"] == item.artifact_id and a["version"] == item.version
                    and a["sha256"] == file.sha256 for a in review.manifest
                )):
                    return
        denied()
    if not file.task_id:
        denied()
    task = db.get(Task, file.task_id)
    original = file.file_id in task.input_file_ids
    if identity.scope == "plan":
        plan = db.get(TaskPlan, identity.resource)
        if (plan and plan.task_id == task.task_id and original and task.status == "PLANNING"
                and plan.status == "DRAFT" and plan.task_revision == task.revision):
            return
    elif identity.scope == "review":
        review = db.get(Review, identity.resource)
        if (review and review.status in {"OPEN", "DISPUTED"}
                and db.get(Order, review.order_id).task_id == task.task_id):
            if original:
                return
            item = db.scalar(select(Artifact).filter_by(file_id=file.file_id))
            if item and any(a["artifact_id"] == item.artifact_id and a["version"] == item.version
                            and a["sha256"] == file.sha256 for a in review.manifest):
                return
    elif identity.scope == "child":
        child, order, sub = active_child(db, identity)
        if task.task_id == order.task_id and file.file_id in (child.metrics or {}).get("inputs", []):
            return
    denied()


def details(file):
    return {k: getattr(file, k) for k in
            ("file_id", "task_id", "filename", "mime_type", "sha256", "size_bytes")}


def fetch(identity, file_id, download=False):
    with transaction() as u:
        file = u.session.get(File, file_id)
        if not file:
            raise Error(404, "文件不存在", 7002)
        authorize(u.session, identity, file)
        info, key = details(file), file.storage_key
        artifact = u.session.scalar(select(Artifact).filter_by(file_id=file_id))
        if artifact:
            producer = u.session.get(Execution, artifact.execution_id)
            info.update(artifact_id=artifact.artifact_id, version=artifact.version, kind=artifact.kind,
                        subtask_id=producer.subtask_id, execution_id=producer.execution_id, tx_id=artifact.tx_id)
    return info, storage.read(key, info["sha256"]) if download else None


def list_artifacts(task_id, actor, cursor=None, limit=50, *, review_id=None):
    def page(u):
        manifest = None
        if review_id:
            review = u.session.get(Review, review_id)
            if not review or u.session.get(Order, review.order_id).task_id != task_id:
                denied()
            review_access(u.session, actor, review, history=True)
            manifest = review.manifest
        else:
            owned_task(u.tasks, actor, task_id)
        query = (select(Artifact, File).join(File, File.file_id == Artifact.file_id)
                 .where(Artifact.task_id == task_id).order_by(Artifact.id))
        if manifest is not None:
            versions = [and_(Artifact.artifact_id == a["artifact_id"], Artifact.version == a["version"],
                             File.sha256 == a["sha256"]) for a in manifest]
            query = query.where(or_(*versions) if versions else False)
        if cursor:
            query = query.where(Artifact.id > cursor)
        rows = u.session.execute(query.limit(limit + 1)).all()
        items = [dict(details(f), artifact_id=a.artifact_id, version=a.version, kind=a.kind,
                      execution_id=a.execution_id, subtask_id=u.session.get(Execution, a.execution_id).subtask_id,
                      tx_id=a.tx_id) for a, f in rows[:limit]]
        return {"items": items, "next_cursor": rows[limit - 1][0].id if len(rows) > limit else None}

    with transaction() as u:
        result = page(u)
        items = result["items"]
        ids = [item["tx_id"] for item in items if item["tx_id"]]
        tx = BlockchainTransaction
        statuses = {}
        if ids:
            rows = u.session.execute(select(tx.tx_id, tx.business_id, tx.status).where(
                tx.tx_type == "SubmitEvidence", tx.tx_id.in_(ids)))
            statuses = {(tid, aid): status for tid, aid, status in rows}
        for item in items:
            item["evidence_status"] = statuses.get((item["tx_id"], item["artifact_id"]), "UNKNOWN")
        return result


def _version(db, child, task_id, sub, kind, version, artifact_id):
    if kind not in storage.KINDS.get(sub.capability, set()):
        raise Error(422, "成果类型不属于本次分工", 7001)
    previous = db.execute(
        select(Artifact, Execution).join(Execution, Execution.execution_id == Artifact.execution_id)
        .where(Artifact.task_id == task_id, Artifact.kind == kind,
               Execution.subtask_id == sub.subtask_id, Execution.order_id == child.order_id)
        .order_by(Artifact.version.desc())
    ).first()
    if not previous:
        if version != 1 or artifact_id:
            raise Error(409, "首次交付应使用版本 1")
        return new_id("ART")
    last, producer = previous
    if (producer.execution_id == child.execution_id or last.artifact_id != artifact_id
            or version != last.version + 1 or (producer.round, producer.attempt) >= (child.round, child.attempt)):
        raise Error(409, "成果版本重复或与原成果不符")
    return artifact_id


def upload(identity, key, filename, data, *, task_id=None, execution_id=None,
           kind=None, version=None, artifact_id=None):
    service = isinstance(identity, Grant)
    if service:
        if identity.scope != "child" or execution_id != identity.resource:
            denied()
        if not task_id or not kind or not version:
            raise Error(422, "缺少交付信息", 7001)
        subject = execution_id
    else:
        identity.require("CLIENT")
        if any(x is not None for x in (task_id, execution_id, kind, version, artifact_id)):
            denied()
        subject = identity.user_id
    info = storage.inspect_bytes(filename, data, kind or "attachment")
    fingerprint = digest(dict(sha256=info["sha256"], filename=filename, task_id=task_id,
                              execution_id=execution_id, kind=kind, version=version, artifact_id=artifact_id))
    file_id = new_id("FIL")
    path = None
    try:
        with transaction() as u:
            db = u.session
            if service:
                task = db.get(Task, task_id, with_for_update=True)
                if not task:
                    denied()
                owner = task.user_id
            else:
                owner = subject
            scope = (subject, "artifact.upload" if service else "file.upload", key)
            saved = u.requests.claim(*scope, fingerprint, file_id)
            if saved is not None:
                if service:
                    child = db.get(Execution, execution_id)
                    if not child or db.get(Order, child.order_id).task_id != task_id:
                        denied()
                return saved
            if service:
                child, order, sub = active_child(db, identity)
                if order.task_id != task_id or task.status != "RUNNING":
                    denied()
                artifact_id = _version(db, child, task_id, sub, kind, version, artifact_id)
            path = storage.store(data)
            precheck = info.pop("precheck", None)
            file = File(file_id=file_id, owner_id=owner, task_id=task_id, storage_key=path, **info)
            db.add(file)
            db.flush()
            result = details(file)
            if service:
                db.add(Artifact(id=new_id("AV"), artifact_id=artifact_id, task_id=task_id,
                                execution_id=execution_id, file_id=file_id, kind=kind, version=version))
                result.update(artifact_id=artifact_id, kind=kind, version=version)
                u.results.event(task_id, "ARTIFACT_CREATED", dict(result, execution_id=execution_id))
            else:
                result["precheck"] = precheck
            u.requests.finish(*scope, result)
        return result
    except BaseException:
        # 提交时若连接中断，先确认没有已提交记录，保留未决原件。
        if path:
            try:
                with transaction() as check:
                    if not check.session.get(File, file_id):
                        (storage.directory() / path).unlink(missing_ok=True)
            except (Error, OSError):
                pass
        raise
