"""保留下架智能体历史，允许同服务标识重新注册。"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    for constraint in sa.inspect(op.get_bind()).get_check_constraints("agents"):
        if all(value in constraint["sqltext"] for value in ("AVAILABLE", "BUSY", "OFFLINE")):
            op.drop_constraint(constraint["name"], "agents", type_="check")
    op.create_check_constraint("ck_agents_status", "agents", "status IN ('AVAILABLE','BUSY','OFFLINE','RETIRED')")


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM agents WHERE status='RETIRED' LIMIT 1")).first():
        raise RuntimeError("存在下架历史，不能降级为不支持 RETIRED 的结构")
    op.drop_constraint("ck_agents_status", "agents", type_="check")
    op.create_check_constraint("ck_agents_status", "agents", "status IN ('AVAILABLE','BUSY','OFFLINE')")
