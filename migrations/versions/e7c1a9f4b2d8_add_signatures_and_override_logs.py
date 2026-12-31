"""add departure signatures and override logs

Revision ID: e7c1a9f4b2d8
Revises: a1c5e9d2f4b7
"""
from alembic import op
import sqlalchemy as sa

revision = "e7c1a9f4b2d8"
down_revision = "a1c5e9d2f4b7"
branch_labels = None
depends_on = None


def _who(prefix):
    return [
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("trip_id", sa.Integer(), sa.ForeignKey("trips.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(f"{prefix}_name", sa.String(100), nullable=False),
        sa.Column(f"{prefix}_account", sa.String(50), nullable=False),
        sa.Column(f"{prefix}_role", sa.String(20), nullable=False),
    ]


def upgrade():
    op.create_table(
        "departure_signatures", *_who("signer"),
        sa.Column("signature_image", sa.Text(), nullable=False),
        sa.Column("departed_at", sa.DateTime()),
        sa.Column("signed_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("trip_id"))
    op.create_table(
        "override_logs", *_who("user"),
        sa.Column("recommendation", sa.String(20), nullable=False),
        sa.Column("decision", sa.String(40), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("conditions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False))
    op.create_index("ix_override_logs_trip_id", "override_logs", ["trip_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION block_audit_change() RETURNS trigger AS $$
            BEGIN RAISE EXCEPTION 'audit records are permanent'; END $$ LANGUAGE plpgsql""")
        for t in ("departure_signatures", "override_logs"):
            op.execute(f"CREATE TRIGGER {t}_permanent BEFORE UPDATE OR DELETE ON {t} "
                       "FOR EACH ROW EXECUTE FUNCTION block_audit_change()")


def downgrade():
    op.drop_table("override_logs")
    op.drop_table("departure_signatures")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION block_audit_change()")
