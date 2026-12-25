"""新验收使用买家确认，旧轮次保留原计票约定。"""
from alembic import op
import sqlalchemy as sa

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('reviews', sa.Column('review_policy', sa.String(32), nullable=False, server_default='MULTI_V1'))
    op.create_check_constraint('ck_reviews_policy', 'reviews', "review_policy IN ('MULTI_V1','BUYER_V1')")


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM reviews WHERE review_policy='BUYER_V1' LIMIT 1")).first():
        raise RuntimeError('存在新验收规则记录，不能丢失规则版本后降级')
    op.drop_constraint('ck_reviews_policy', 'reviews', type_='check')
    op.drop_column('reviews', 'review_policy')
