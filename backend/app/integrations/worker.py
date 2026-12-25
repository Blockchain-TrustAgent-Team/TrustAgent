"""显式启动的回查进程。01 可直接调用函数或选择独立运行。"""
import argparse
import logging
import time

from sqlalchemy import select

from backend.app.core.wiring import transaction
from backend.app.domain.common import Error
from backend.app.integrations import ai, chain, recovery
from backend.app.models import Agent, Artifact, Execution, Order, Task, TaskPlan

log = logging.getLogger("trustagent.bridge")


def run_once():
    with transaction() as u:
        db = u.session
        plans = list(db.scalars(select(TaskPlan.plan_id).join(Task).where(
            TaskPlan.status == "DRAFT", Task.status == "PLANNING",
            TaskPlan.task_revision == Task.revision)))
        pending = list(db.scalars(select(Order.order_id).filter_by(status="CONFIRMING")))
        active = list(db.scalars(select(Order.order_id).where(
            Order.status.in_(("ESCROWED", "REVIEWING", "REVISING")))))
        running = list(db.scalars(select(Execution.execution_id).join(Order).where(
            ((Execution.parent_execution_id.is_not(None) & (Execution.status == "RUNNING"))
             | (Execution.parent_execution_id.is_(None) & (Execution.status == "PENDING"))),
            (Order.status.in_(("ESCROWED", "REVISING"))
             | ((Order.status == "REFUNDED") & (Order.refund_reason == "EXECUTION_FAILED")
                & Execution.parent_execution_id.is_not(None) & (Execution.attempt == 2))))))
        missing = db.execute(select(Artifact.artifact_id, Artifact.version)
                             .where(Artifact.tx_id.is_(None))).all()
        agents = list(db.scalars(select(Agent.agent_id).where(Agent.registration_tx_id.is_not(None))))
    work = [(ai.sync_agent, (aid,)) for aid in agents]
    work += [(ai.sync_plan, (pid,)) for pid in plans]
    work += [(chain.escrow, (oid,)) for oid in pending]
    work += [(chain.verify_delivery, tuple(args)) for args in missing]
    work += [(recovery.recover_execution, (eid,)) for eid in running]
    work += [(chain.reconcile_terminal, (oid,)) for oid in active]
    errors = 0
    for method, args in work:
        try:
            method(*args)
        except Error as exc:
            log.warning("%s %s 待处理 HTTP %d code=%d", method.__name__, args[0], exc.status, exc.code)
            errors += 1
    return len(work), errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    while True:
        count, errors = run_once()
        if args.once:
            print(f"本轮检查 {count} 项，待核验 {errors} 项")
            return
        time.sleep(5)


if __name__ == "__main__":
    main()
