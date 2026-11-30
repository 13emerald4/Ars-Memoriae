"""Per-axis (Solution / Tests) scores and comments on review_logs

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-30
"""

import sqlalchemy as sa

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

COLUMNS = (
    ("solution_score", sa.Float),
    ("solution_grade", sa.Text),
    ("solution_reasoning", sa.Text),
    ("tests_score", sa.Float),
    ("tests_grade", sa.Text),
    ("tests_reasoning", sa.Text),
)


def upgrade() -> None:
    with op.batch_alter_table("review_logs") as batch_op:
        for name, type_ in COLUMNS:
            batch_op.add_column(sa.Column(name, type_(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("review_logs") as batch_op:
        for name, _ in reversed(COLUMNS):
            batch_op.drop_column(name)
