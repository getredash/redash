"""add oauth server tables

Revision ID: 3c1f0e6b7a52
Revises: 2f2a8a6f9c21
Create Date: 2026-12-31 08:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from redash.models.base import key_type


# revision identifiers, used by Alembic.
revision = '3c1f0e6b7a52'
down_revision = '2f2a8a6f9c21'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "oauth_clients",
        sa.Column("id", key_type("OAuthClient"), primary_key=True),
        sa.Column("org_id", key_type("Organization"), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("client_secret_hash", sa.String(64), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("redirect_uris", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String(64)), nullable=False),
        sa.Column("disabled_at", sa.DateTime(True), nullable=True),
        sa.Column("updated_at", sa.DateTime(True), nullable=False),
        sa.Column("created_at", sa.DateTime(True), nullable=False),
    )
    op.create_index("oauth_clients_org_id_client_id", "oauth_clients", ["org_id", "client_id"], unique=True)

    op.create_table(
        "oauth_grants",
        sa.Column("id", key_type("OAuthGrant"), primary_key=True),
        sa.Column(
            "client_id", key_type("OAuthClient"), sa.ForeignKey("oauth_clients.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("user_id", key_type("User"), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String(64)), nullable=False),
        sa.Column("resource", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(True), nullable=True),
    )
    op.create_index("ix_oauth_grants_client_id", "oauth_grants", ["client_id"])
    op.create_index("ix_oauth_grants_user_id", "oauth_grants", ["user_id"])

    op.create_table(
        "oauth_authorization_codes",
        sa.Column("id", key_type("OAuthAuthorizationCode"), primary_key=True),
        sa.Column(
            "grant_id", key_type("OAuthGrant"), sa.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("code_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("redirect_uri", sa.Text(), nullable=False),
        sa.Column("code_challenge", sa.String(128), nullable=False),
        sa.Column("expires_at", sa.DateTime(True), nullable=False),
        sa.Column("used_at", sa.DateTime(True), nullable=True),
    )
    op.create_index("ix_oauth_authorization_codes_grant_id", "oauth_authorization_codes", ["grant_id"])

    op.create_table(
        "oauth_tokens",
        sa.Column("id", key_type("OAuthToken"), primary_key=True),
        sa.Column(
            "grant_id", key_type("OAuthGrant"), sa.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("scopes", postgresql.ARRAY(sa.String(64)), nullable=False),
        sa.Column("access_token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("access_expires_at", sa.DateTime(True), nullable=False),
        sa.Column("refresh_token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("refresh_expires_at", sa.DateTime(True), nullable=False),
        sa.Column("refresh_used_at", sa.DateTime(True), nullable=True),
        sa.Column("created_at", sa.DateTime(True), nullable=False),
    )
    op.create_index("ix_oauth_tokens_grant_id", "oauth_tokens", ["grant_id"])


def downgrade():
    op.drop_table("oauth_tokens")
    op.drop_table("oauth_authorization_codes")
    op.drop_table("oauth_grants")
    op.drop_table("oauth_clients")
