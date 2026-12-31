"""add contract signatures"""
from alembic import op
import sqlalchemy as sa

revision = "a7c2e9d41b60"
down_revision = "f3c4d5e6f7a8"
branch_labels = None
depends_on = None


def upgrade():
    def col(name, type_, *args, **kw):
        return sa.Column(name, type_, *args, nullable=False, **kw)

    op.create_table(
        "contract_signatures",
        sa.Column("id", sa.Integer, primary_key=True),
        col("contract_id", sa.String(40)), col("contract_version", sa.String(20)),
        col("trip_id", sa.Integer, sa.ForeignKey("trips.id")),
        col("boat_id", sa.Integer, sa.ForeignKey("boats.id")),
        col("signer_role", sa.String(20)),
        col("user_id", sa.Integer, sa.ForeignKey("users.id")),
        col("signer_name", sa.String(100)), col("signer_account", sa.String(50)),
        col("signature_image", sa.Text), col("agreed", sa.Boolean),
        col("signed_at", sa.DateTime), col("seal", sa.String(64)),
        sa.UniqueConstraint("contract_id", "signer_role"))
    op.create_index("ix_contract_signatures_trip_id", "contract_signatures", ["trip_id"])
    op.create_table(
        "saved_signatures",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True),
        col("signature_image", sa.Text))


def downgrade():
    op.drop_table("saved_signatures")
    op.drop_table("contract_signatures")
