"""Add per-call Antigravity quota delta and pool columns to antigravity_usage_logs.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-05
"""

import sqlalchemy as sa

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("antigravity_usage_logs", sa.Column("quota_pool", sa.Text(), nullable=True))
    op.add_column(
        "antigravity_usage_logs", sa.Column("quota_5h_delta_pct", sa.Float(), nullable=True)
    )
    op.add_column(
        "antigravity_usage_logs", sa.Column("quota_weekly_delta_pct", sa.Float(), nullable=True)
    )
    op.add_column(
        "antigravity_usage_logs", sa.Column("quota_5h_reset_at", sa.Text(), nullable=True)
    )
    op.add_column(
        "antigravity_usage_logs", sa.Column("quota_weekly_reset_at", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("antigravity_usage_logs", "quota_weekly_reset_at")
    op.drop_column("antigravity_usage_logs", "quota_5h_reset_at")
    op.drop_column("antigravity_usage_logs", "quota_weekly_delta_pct")
    op.drop_column("antigravity_usage_logs", "quota_5h_delta_pct")
    op.drop_column("antigravity_usage_logs", "quota_pool")
