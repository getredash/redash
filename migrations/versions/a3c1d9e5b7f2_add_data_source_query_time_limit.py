"""add query_time_limit to data_sources

Revision ID: a3c1d9e5b7f2
Revises: 2f2a8a6f9c21
Create Date: 2026-12-09 23:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a3c1d9e5b7f2'
down_revision = '2f2a8a6f9c21'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('data_sources', sa.Column('query_time_limit', sa.Integer(), nullable=True))


def downgrade():
    op.drop_column('data_sources', 'query_time_limit')
