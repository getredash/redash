"""add trigram index on the titles in search_documents

Finds parts of words and typos. Needs the pg_trgm extension, and is left out if it can't be
installed: search works without it too.

Revision ID: c4e27a9d6b10
Revises: 8b1d5c0e47f3
Create Date: 2026-12-31 13:00:00.000000

"""
from alembic import op

from redash.models.search import create_title_index, install_trigram_extension


# revision identifiers, used by Alembic.
revision = 'c4e27a9d6b10'
down_revision = '8b1d5c0e47f3'
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    install_trigram_extension(connection)
    create_title_index(connection)


def downgrade():
    # Something else might use the extension by now.
    op.execute("DROP INDEX IF EXISTS search_documents_title_trigram")
