"""add privacy consent record to registrations

Revision ID: a1c5e9d2f4b7
Revises: b6e79bc6751a

Existing rows stay NULL: consent is never assumed or backfilled.
"""
from alembic import op
import sqlalchemy as sa

revision = "a1c5e9d2f4b7"
down_revision = "b6e79bc6751a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("registrations", sa.Column("privacy_consent", sa.Boolean(), nullable=True))
    op.add_column("registrations", sa.Column("privacy_consent_at", sa.DateTime(), nullable=True))
    op.add_column("registrations", sa.Column("privacy_notice_version", sa.String(length=20), nullable=True))


def downgrade():
    op.drop_column("registrations", "privacy_notice_version")
    op.drop_column("registrations", "privacy_consent_at")
    op.drop_column("registrations", "privacy_consent")
