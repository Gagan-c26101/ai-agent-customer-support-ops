"""add human review audit fields

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("support_cases", sa.Column("review_reason", sa.Text(), nullable=True))
    op.add_column("support_cases", sa.Column("review_decision", sa.String(length=32), nullable=True))
    op.add_column("support_cases", sa.Column("review_note", sa.Text(), nullable=True))
    op.add_column("support_cases", sa.Column("reviewed_by", sa.String(length=64), nullable=True))
    op.add_column("support_cases", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("support_cases", "reviewed_at")
    op.drop_column("support_cases", "reviewed_by")
    op.drop_column("support_cases", "review_note")
    op.drop_column("support_cases", "review_decision")
    op.drop_column("support_cases", "review_reason")
