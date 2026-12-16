"""add reviewer assignment to support cases

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("support_cases", sa.Column("assigned_reviewer", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_support_cases_tenant_assigned_reviewer",
        "support_cases",
        ["tenant_id", "assigned_reviewer", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_support_cases_tenant_assigned_reviewer", table_name="support_cases")
    op.drop_column("support_cases", "assigned_reviewer")
