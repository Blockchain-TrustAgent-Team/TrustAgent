"""开发库初始化。仅在显式传入 --catalog 时添加样例服务，不发行积分。"""

import argparse
import os

from sqlalchemy.dialects.postgresql import insert

from backend.app.core.database import get_engine
from backend.app.core.passwords import hash_password
from backend.app.models import Agent, Organization, User

ORGS = [
    ("需求方企业", "CLIENT"),
    ("智数科技", "PROVIDER"),
    ("智析科技", "PROVIDER"),
    ("联盟监督中心", "SUPERVISOR"),
]
USERS = [
    ("buyer1", 1),
    ("buyer2", 1),
    ("provider2", 2),
    ("provider3", 3),
    ("supervisor", 4),
]
SAMPLES = [
    ("CleanBot", 2, "data_cleaning", 100),
    ("DataPro", 2, "data_analysis", 200),
    ("ChartBot", 3, "visualization", 150),
    ("InsightAI", 3, "insight", 200),
    ("ReportGPT", 3, "report", 250),
]


def seed(password: str, *, catalog: bool = False) -> None:
    if not 12 <= len(password) <= 256:
        raise ValueError("请在本地设置 12 到 256 位 DEMO_PASSWORD")
    with get_engine().begin() as db:
        for num, (name, role) in enumerate(ORGS, 1):
            db.execute(
                insert(Organization)
                .values(
                    org_id=f"ORG-{num:03}",
                    name=name,
                    org_type=role,
                    msp_id=f"Org{num}MSP",
                    status="ACTIVE",
                )
                .on_conflict_do_nothing(index_elements=["org_id"])
            )
        for num, (username, org) in enumerate(USERS, 1):
            user_id = f"USR-{num:03}"
            db.execute(
                insert(User)
                .values(
                    user_id=user_id,
                    username=username,
                    password_hash=hash_password(password),
                    org_id=f"ORG-{org:03}",
                    role=ORGS[org - 1][1],
                    status="ACTIVE",
                    fabric_identity_id=user_id,
                    wallet_id=user_id if org == 1 else None,
                )
                .on_conflict_do_nothing(index_elements=["user_id"])
            )
        if catalog:
            for num, (name, org, capability, price) in enumerate(SAMPLES, 1):
                db.execute(
                    insert(Agent)
                    .values(
                        agent_id=f"AGT-{num:03}",
                        name=name,
                        org_id=f"ORG-{org:03}",
                        price=price,
                        capabilities=[capability],
                        service_key=f"demo-{capability}",
                        description="独立开发样例，未上链",
                        status="AVAILABLE",
                    )
                    .on_conflict_do_nothing(index_elements=["agent_id"])
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", action="store_true")
    seed(os.getenv("DEMO_PASSWORD", ""), catalog=parser.parse_args().catalog)
