"""Separate Solution / Tests score history for code cards

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-30
"""

import sqlalchemy as sa

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "code_grade_attempts",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            primary_key=True,
        ),
        sa.Column(
            "card_id", sa.Uuid(), sa.ForeignKey("cards.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("graded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("solution_score", sa.Float(), nullable=True),
        sa.Column("tests_score", sa.Float(), nullable=True),
        sa.Column("model_used", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_code_grade_attempts_card_time", "code_grade_attempts", ["card_id", "graded_at"]
    )
    # Reviews confirmed since 0029 already carry both scores: start the history with them.
    op.execute(
        """
        INSERT INTO code_grade_attempts (card_id, graded_at, solution_score, tests_score)
        SELECT card_id, reviewed_at, solution_score, tests_score
        FROM review_logs
        WHERE solution_score IS NOT NULL OR tests_score IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_code_grade_attempts_card_time", table_name="code_grade_attempts")
    op.drop_table("code_grade_attempts")
