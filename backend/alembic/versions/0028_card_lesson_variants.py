"""Add variants JSON column to card_lessons for easy/medium/hard Socratic lessons

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-28
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

# Frozen type expression so future model refactors never rewrite migration history.
JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    with op.batch_alter_table("card_lessons") as batch_op:
        batch_op.add_column(
            sa.Column("variants", JSONType, nullable=False, server_default="{}")
        )


def downgrade() -> None:
    with op.batch_alter_table("card_lessons") as batch_op:
        batch_op.drop_column("variants")
