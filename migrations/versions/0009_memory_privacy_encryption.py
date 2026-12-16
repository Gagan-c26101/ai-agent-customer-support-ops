"""add customer memory consent and envelope encryption

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("customer_memories", "value", existing_type=sa.String(length=500), nullable=True)
    op.add_column("customer_memories", sa.Column("encrypted_value", sa.Text(), nullable=True))
    op.add_column("customer_memories", sa.Column("encrypted_data_key", sa.Text(), nullable=True))
    op.add_column("customer_memories", sa.Column("encryption_nonce", sa.String(length=64), nullable=True))
    op.add_column("customer_memories", sa.Column("encryption_key_id", sa.String(length=256), nullable=True))
    op.create_table(
        "customer_memory_consents",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", sa.String(length=120), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.String(length=64), nullable=False),
        sa.Column("consented_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("consent_note", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("tenant_id", "customer_id", name="uq_customer_memory_consent_tenant_customer"),
    )
    op.create_index("ix_customer_memory_consent_tenant_customer", "customer_memory_consents", ["tenant_id", "customer_id"])
    op.execute("""
        CREATE POLICY tenant_isolation ON customer_memory_consents
        USING (tenant_id = current_setting('app.tenant_id', true))
        WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
    """)
    op.execute("ALTER TABLE customer_memory_consents ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_memory_consents FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("ALTER TABLE customer_memory_consents NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE customer_memory_consents DISABLE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON customer_memory_consents")
    op.drop_index("ix_customer_memory_consent_tenant_customer", table_name="customer_memory_consents")
    op.drop_table("customer_memory_consents")
    op.drop_column("customer_memories", "encryption_key_id")
    op.drop_column("customer_memories", "encryption_nonce")
    op.drop_column("customer_memories", "encrypted_data_key")
    op.drop_column("customer_memories", "encrypted_value")
    op.alter_column("customer_memories", "value", existing_type=sa.String(length=500), nullable=False)
