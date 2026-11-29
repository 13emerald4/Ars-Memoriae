"""Add tutor_sessions table for persistent Jane Street Socratic Tutor sessions

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-27
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

# Frozen type expression so future model refactors never rewrite migration history.
JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "tutor_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("deck_id", sa.Uuid(), sa.ForeignKey("decks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("card_id", sa.Uuid(), sa.ForeignKey("cards.id", ondelete="SET NULL"), nullable=True),
        sa.Column("scope", sa.Text(), nullable=False, server_default="deck"),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("target_level", sa.SmallInteger(), nullable=False, server_default="4"),
        sa.Column("phase", sa.Text(), nullable=False, server_default="diagnostic"),
        sa.Column("difficulty_bias", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("branches", JSONType, nullable=False, server_default="[]"),
        sa.Column("active_branch_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("subskills", JSONType, nullable=False, server_default="[]"),
        sa.Column("current_subskill_id", sa.Text(), nullable=True),
        sa.Column("diagnostic_queue", JSONType, nullable=False, server_default="[]"),
        sa.Column("final_queue", JSONType, nullable=False, server_default="[]"),
        sa.Column("turn_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("turns_since_review", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("awaiting_devils_advocate", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("messages", JSONType, nullable=False, server_default="[]"),
        sa.Column("model_used", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("scope IN ('deck','card')", name="ck_tutor_sessions_scope"),
        sa.CheckConstraint("target_level IN (4, 5)", name="ck_tutor_sessions_target"),
        sa.CheckConstraint(
            "phase IN ('diagnostic','teaching','final_assessment','completed')",
            name="ck_tutor_sessions_phase",
        ),
    )
    op.create_index("idx_tutor_sessions_user_updated", "tutor_sessions", ["user_id", "updated_at"])
    op.create_index("idx_tutor_sessions_user_deck", "tutor_sessions", ["user_id", "deck_id"])
    op.create_index("idx_tutor_sessions_user_card", "tutor_sessions", ["user_id", "card_id"])


def downgrade() -> None:
    op.drop_index("idx_tutor_sessions_user_card", table_name="tutor_sessions")
    op.drop_index("idx_tutor_sessions_user_deck", table_name="tutor_sessions")
    op.drop_index("idx_tutor_sessions_user_updated", table_name="tutor_sessions")
    op.drop_table("tutor_sessions")
