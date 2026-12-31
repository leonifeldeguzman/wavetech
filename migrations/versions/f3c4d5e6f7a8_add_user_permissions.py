"""add users.permissions"""
from alembic import op
import sqlalchemy as sa

revision = "f3c4d5e6f7a8"
down_revision = "f2b3c4d5e6f7"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("permissions", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("users", "permissions")
