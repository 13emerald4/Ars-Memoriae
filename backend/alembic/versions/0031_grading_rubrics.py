"""Add orthogonal grading standard and custom rubric columns on users and decks.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-01
"""

import sqlalchemy as sa

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("grading_standard", sa.Text(), nullable=False, server_default="standard"),
    )
    op.add_column(
        "users",
        sa.Column("grading_rubric", sa.Text(), nullable=True),
    )
    op.add_column(
        "decks",
        sa.Column("grading_standard_override", sa.Text(), nullable=True),
    )
    op.add_column(
        "decks",
        sa.Column("grading_rubric_override", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("decks", "grading_rubric_override")
    op.drop_column("decks", "grading_standard_override")
    op.drop_column("users", "grading_rubric")
    op.drop_column("users", "grading_standard")
