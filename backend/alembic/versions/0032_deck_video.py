"""Add video_url and video_chapters columns on decks.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "decks",
        sa.Column("video_url", sa.Text(), nullable=True),
    )
    op.add_column(
        "decks",
        sa.Column("video_chapters", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("decks", "video_chapters")
    op.drop_column("decks", "video_url")
