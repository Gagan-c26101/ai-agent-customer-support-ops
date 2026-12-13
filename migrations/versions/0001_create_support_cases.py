"""create support cases

Revision ID: 0001
Revises:
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "support_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=120), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("issue_type", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="received"),
        sa.Column("request_text", sa.Text(), nullable=False),
        sa.Column("diagnosis", sa.Text(), nullable=True),
        sa.Column("response_text", sa.Text(), nullable=True),
        sa.Column("investigation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_support_cases_tenant_id", "support_cases", ["tenant_id"])
    op.create_index("ix_support_cases_customer_id", "support_cases", ["customer_id"])
    op.create_index("ix_support_cases_tenant_created", "support_cases", ["tenant_id", "created_at"])
    op.create_index("ix_support_cases_status", "support_cases", ["status"])


def downgrade() -> None:
    op.drop_index("ix_support_cases_status", table_name="support_cases")
    op.drop_index("ix_support_cases_tenant_created", table_name="support_cases")
    op.drop_index("ix_support_cases_customer_id", table_name="support_cases")
    op.drop_index("ix_support_cases_tenant_id", table_name="support_cases")
    op.drop_table("support_cases")
