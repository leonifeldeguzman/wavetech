"""add activity_logs.user_role"""
from alembic import op
import sqlalchemy as sa

revision = "f2b3c4d5e6f7"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("activity_logs", sa.Column("user_role", sa.String(20), nullable=True))


def downgrade():
    op.drop_column("activity_logs", "user_role")
