"""Clients, grants and tokens of the OAuth authorization server (redash.authentication.oauth_server).

Authorization codes, tokens and client secrets are long random strings, so an unsalted SHA-256
is enough to make a leaked database useless for impersonating anyone.
"""

import hashlib
import hmac
import re
from datetime import timedelta
from urllib.parse import urlsplit

from authlib.oauth2.rfc6749 import ClientMixin
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import contains_eager
from sqlalchemy_utils.models import generic_repr

from redash import settings
from redash.utils import utcnow

from .base import Column, db, key_type, primary_key
from .mixins import BelongsToOrgMixin, TimestampMixin
from .organizations import Organization
from .users import User

LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def hash_secret(value):
    return hashlib.sha256(value.encode()).hexdigest()


def is_loopback_redirect_uri(uri):
    parts = urlsplit(uri)
    return parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS


def validate_redirect_uri(uri):
    """Raises ValueError unless the URI is one that a client may register."""
    parts = urlsplit(uri)
    # Accessing the port validates it.
    parts.port
    if not parts.hostname or parts.username is not None or parts.password is not None:
        raise ValueError(f"Invalid redirect URI: {uri}")
    if re.search(r"[\s\\\x00-\x1f\x7f]", uri):
        raise ValueError(f"Invalid redirect URI: {uri}")
    if "#" in uri:
        raise ValueError(f"Redirect URI must not have a fragment: {uri}")
    if parts.scheme != "https" and not is_loopback_redirect_uri(uri):
        raise ValueError(f"Redirect URI must use https, or http on localhost: {uri}")


def redirect_uri_matches(registered, requested):
    if registered == requested:
        return True
    if not is_loopback_redirect_uri(registered):
        return False
    # Native apps listen on whatever port is free, so the port of a loopback URI is ignored
    # (RFC 8252, section 7.3). Everything else still has to be identical.
    prefix, rest = re.fullmatch(r"(http://(?:\[::1\]|[^/:?]+))(?::\d+)?(.*)", registered, re.IGNORECASE).groups()
    return re.fullmatch(re.escape(prefix) + r"(?::\d{1,5})?" + re.escape(rest), requested) is not None


@generic_repr("id", "client_id", "name", "org_id")
class OAuthClient(TimestampMixin, BelongsToOrgMixin, db.Model, ClientMixin):
    id = primary_key("OAuthClient")
    org_id = Column(key_type("Organization"), db.ForeignKey("organizations.id"), nullable=False)
    org = db.relationship(Organization)
    # Text, because a client can be identified by a URL.
    client_id = Column(db.Text, nullable=False)
    # Empty for public clients, which can't keep a secret.
    client_secret_hash = Column(db.String(64), nullable=True)
    name = Column(db.String(255), nullable=False)
    redirect_uris = Column(ARRAY(db.Text), nullable=False)
    scopes = Column(ARRAY(db.String(64)), nullable=False)
    disabled_at = Column(db.DateTime(True), nullable=True)

    __tablename__ = "oauth_clients"
    __table_args__ = (db.Index("oauth_clients_org_id_client_id", "org_id", "client_id", unique=True),)

    @classmethod
    def get_enabled(cls, client_id, org):
        return cls.query.filter(cls.org == org, cls.client_id == client_id, cls.disabled_at.is_(None)).one_or_none()

    @property
    def is_self_described(self):
        """Whether the ID is the URL of the client's details, instead of one that an admin created."""
        return self.client_id.startswith("https://")

    @property
    def is_confidential(self):
        return self.client_secret_hash is not None

    # Authlib's client interface:

    def get_client_id(self):
        return self.client_id

    def get_default_redirect_uri(self):
        # Clients always have to say where to redirect to.
        return None

    def get_allowed_scope(self, scope):
        """The requested scopes this client may have, or None when there are none."""
        requested = scope.split() if scope else [settings.OAUTH_SERVER_DEFAULT_SCOPE]
        allowed = [s for s in dict.fromkeys(requested) if s in self.scopes]
        return " ".join(allowed) or None

    def check_redirect_uri(self, redirect_uri):
        return any(redirect_uri_matches(registered, redirect_uri) for registered in self.redirect_uris)

    def check_client_secret(self, client_secret):
        return self.is_confidential and hmac.compare_digest(self.client_secret_hash, hash_secret(client_secret))

    def check_endpoint_auth_method(self, method, endpoint):
        if self.is_confidential:
            return method in ("client_secret_basic", "client_secret_post")
        return method == "none"

    def check_response_type(self, response_type):
        return response_type == "code"

    def check_grant_type(self, grant_type):
        return grant_type in ("authorization_code", "refresh_token")


@generic_repr("id", "client_id", "user_id", "scopes", "revoked_at")
class OAuthGrant(db.Model):
    """A user's approval of a client. Its codes and tokens stop working once it's revoked."""

    id = primary_key("OAuthGrant")
    client_id = Column(
        key_type("OAuthClient"), db.ForeignKey("oauth_clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client = db.relationship(OAuthClient)
    user_id = Column(key_type("User"), db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    user = db.relationship(User)
    scopes = Column(ARRAY(db.String(64)), nullable=False)
    # What the tokens may be used for (their audience).
    resource = Column(db.Text, nullable=False)
    created_at = Column(db.DateTime(True), default=db.func.now(), nullable=False)
    revoked_at = Column(db.DateTime(True), nullable=True)

    __tablename__ = "oauth_grants"

    @classmethod
    def connected(cls):
        """Grants that currently give a client access, or that it can use to get access."""
        now = utcnow()
        tokens = OAuthToken.query.filter(
            OAuthToken.grant_id == cls.id,
            db.or_(
                OAuthToken.access_expires_at > now,
                db.and_(OAuthToken.refresh_expires_at > now, OAuthToken.refresh_used_at.is_(None)),
            ),
        )
        return (
            cls.query.join(cls.client)
            .join(cls.user)
            .filter(
                cls.revoked_at.is_(None),
                OAuthClient.disabled_at.is_(None),
                User.disabled_at.is_(None),
                tokens.exists(),
            )
        )

    @property
    def is_active(self):
        return self.revoked_at is None and self.client.disabled_at is None and not self.user.is_disabled

    def revoke(self):
        if self.revoked_at is None:
            self.revoked_at = utcnow()


@generic_repr("id", "grant_id", "expires_at", "used_at")
class OAuthAuthorizationCode(db.Model):
    id = primary_key("OAuthAuthorizationCode")
    grant_id = Column(
        key_type("OAuthGrant"), db.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    grant = db.relationship(OAuthGrant)
    code_hash = Column(db.String(64), nullable=False, unique=True)
    redirect_uri = Column(db.Text, nullable=False)
    code_challenge = Column(db.String(128), nullable=False)
    expires_at = Column(db.DateTime(True), nullable=False)
    used_at = Column(db.DateTime(True), nullable=True)

    __tablename__ = "oauth_authorization_codes"

    @classmethod
    def lock(cls, code, client):
        """Find the client's code, and keep others from using it until the transaction ends."""
        return (
            cls.query.join(cls.grant)
            .options(contains_eager(cls.grant))
            .filter(cls.code_hash == hash_secret(code), OAuthGrant.client_id == client.id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    # Authlib's authorization code interface:

    def get_redirect_uri(self):
        return self.redirect_uri

    def get_scope(self):
        return " ".join(self.grant.scopes)

    @property
    def code_challenge_method(self):
        return "S256"


@generic_repr("id", "grant_id", "access_expires_at", "refresh_expires_at")
class OAuthToken(db.Model):
    """An access token and the refresh token that was issued with it."""

    id = primary_key("OAuthToken")
    grant_id = Column(
        key_type("OAuthGrant"), db.ForeignKey("oauth_grants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    grant = db.relationship(OAuthGrant)
    # A refresh request can ask for less than the grant's scopes.
    scopes = Column(ARRAY(db.String(64)), nullable=False)
    access_token_hash = Column(db.String(64), nullable=False, unique=True)
    access_expires_at = Column(db.DateTime(True), nullable=False)
    refresh_token_hash = Column(db.String(64), nullable=False, unique=True)
    refresh_expires_at = Column(db.DateTime(True), nullable=False)
    # Used refresh tokens are kept until they expire, so that using one again is noticed.
    refresh_used_at = Column(db.DateTime(True), nullable=True)
    created_at = Column(db.DateTime(True), default=db.func.now(), nullable=False)

    __tablename__ = "oauth_tokens"

    @classmethod
    def get_by_access_token(cls, token):
        return cls.query.filter(cls.access_token_hash == hash_secret(token)).one_or_none()

    @classmethod
    def get_by_refresh_token(cls, token):
        return cls.query.filter(cls.refresh_token_hash == hash_secret(token)).one_or_none()

    @classmethod
    def lock_refresh_token(cls, token, client):
        return (
            cls.query.join(cls.grant)
            .options(contains_eager(cls.grant))
            .filter(cls.refresh_token_hash == hash_secret(token), OAuthGrant.client_id == client.id)
            .with_for_update()
            .populate_existing()
            .one_or_none()
        )

    @property
    def is_access_token_valid(self):
        return self.access_expires_at > utcnow() and self.grant.is_active

    # Authlib's token interface:

    def check_client(self, client):
        return self.grant.client_id == client.id

    def get_scope(self):
        # Only used when refreshing: the new refresh token keeps all of the grant's scopes.
        return " ".join(self.grant.scopes)


def delete_expired_oauth_data():
    """Delete expired codes and tokens, and the grants that are left with neither."""
    now = utcnow()
    OAuthToken.query.filter(OAuthToken.access_expires_at < now, OAuthToken.refresh_expires_at < now).delete(
        synchronize_session=False
    )
    # Used codes outlive their expiration for a day, so that using one again is noticed.
    OAuthAuthorizationCode.query.filter(OAuthAuthorizationCode.expires_at < now - timedelta(days=1)).delete(
        synchronize_session=False
    )
    OAuthGrant.query.filter(
        ~OAuthToken.query.filter(OAuthToken.grant_id == OAuthGrant.id).exists(),
        ~OAuthAuthorizationCode.query.filter(OAuthAuthorizationCode.grant_id == OAuthGrant.id).exists(),
    ).delete(synchronize_session=False)
    db.session.commit()
