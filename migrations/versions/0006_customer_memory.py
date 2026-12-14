"""add tenant-scoped consented customer memory

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("audit_events", "actor_type", type_=sa.String(length=64), existing_type=sa.String(length=40), existing_nullable=False)
    op.create_table(
        "customer_memories",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=120), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("memory_key", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("value", sa.String(length=500), nullable=False),
        sa.Column("consented_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("consent_note", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "customer_id", "memory_key",
            name="uq_customer_memory_tenant_customer_key",
        ),
    )
    op.create_index(
        "ix_customer_memory_lookup",
        "customer_memories",
        ["tenant_id", "customer_id", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_customer_memory_lookup", table_name="customer_memories")
    op.drop_table("customer_memories")
    op.alter_column("audit_events", "actor_type", type_=sa.String(length=40), existing_type=sa.String(length=64), existing_nullable=False)
