"""Add user_id to lexicon_cache and missing foreign-key indexes.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-12
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("lexicon_cache") as batch_op:
        batch_op.add_column(sa.Column("user_id", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            "fk_lexicon_cache_user_id",
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
    op.create_index("idx_lexicon_user_term", "lexicon_cache", ["user_id", "term_normalized"])

    op.create_index("idx_decks_user", "decks", ["user_id"])
    op.create_index("idx_decks_user_parent", "decks", ["user_id", "parent_id"])
    op.create_index("idx_note_types_user", "note_types", ["user_id"])
    op.create_index("idx_notes_user", "notes", ["user_id"])
    op.create_index("idx_cards_note", "cards", ["note_id"])
    op.create_index("idx_cards_origin_extract", "cards", ["origin_extract_id"])
    op.create_index("idx_sources_user", "sources", ["user_id"])
    op.create_index("idx_imports_user", "imports", ["user_id"])
    op.create_index("idx_leech_suggestions_card_status", "leech_suggestions", ["card_id", "status"])
    op.create_index("idx_card_references_extract", "card_references", ["extract_id"])
    op.create_index("idx_media_assets_note", "media_assets", ["note_id"])


def downgrade() -> None:
    op.drop_index("idx_media_assets_note", table_name="media_assets")
    op.drop_index("idx_card_references_extract", table_name="card_references")
    op.drop_index("idx_leech_suggestions_card_status", table_name="leech_suggestions")
    op.drop_index("idx_imports_user", table_name="imports")
    op.drop_index("idx_sources_user", table_name="sources")
    op.drop_index("idx_cards_origin_extract", table_name="cards")
    op.drop_index("idx_cards_note", table_name="cards")
    op.drop_index("idx_notes_user", table_name="notes")
    op.drop_index("idx_note_types_user", table_name="note_types")
    op.drop_index("idx_decks_user_parent", table_name="decks")
    op.drop_index("idx_decks_user", table_name="decks")

    op.drop_index("idx_lexicon_user_term", table_name="lexicon_cache")
    with op.batch_alter_table("lexicon_cache") as batch_op:
        batch_op.drop_constraint("fk_lexicon_cache_user_id", type_="foreignkey")
        batch_op.drop_column("user_id")
