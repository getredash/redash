"""add search_documents

Only creates the table. A background job fills it, so that large installs don't have to wait for it
while upgrading.

Revision ID: 8b1d5c0e47f3
Revises: 2f2a8a6f9c21
Create Date: 2026-12-31 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from redash.models.base import key_type


# revision identifiers, used by Alembic.
revision = '8b1d5c0e47f3'
down_revision = '2f2a8a6f9c21'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "search_documents",
        sa.Column("object_type", sa.String(32), nullable=False),
        sa.Column("object_id", key_type("SearchDocument"), autoincrement=False, nullable=False),
        sa.Column("org_id", key_type("Organization"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"]),
        sa.PrimaryKeyConstraint("object_type", "object_id"),
    )
    op.create_index(
        "search_documents_search_vector", "search_documents", ["search_vector"], postgresql_using="gin"
    )


def downgrade():
    op.drop_table("search_documents")
