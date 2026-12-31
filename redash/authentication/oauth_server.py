"""Redash as an OAuth authorization server: lets users give other applications access to Redash.

This is the opposite of the google_oauth and oidc modules, which are for signing in to Redash
with an account from elsewhere.

Implements the authorization code flow of OAuth 2.1, along with:

- PKCE (RFC 7636), always required and only with S256
- Authorization server metadata (RFC 8414)
- Protected resource metadata (RFC 9728), for the API
- Token revocation (RFC 7009)
- Resource indicators (RFC 8707)
- Issuer identification (RFC 9207)
- Clients that aren't registered in advance (see the oauth_client_metadata module)
"""

import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from authlib.common.security import is_secure_transport
from authlib.integrations.flask_oauth2 import AuthorizationServer
from authlib.integrations.flask_oauth2.requests import FlaskOAuth2Payload
from authlib.oauth2 import OAuth2Error
from authlib.oauth2.rfc6749 import InvalidRequestError, OAuth2Request, grants
from authlib.oauth2.rfc6750 import BearerTokenGenerator
from authlib.oauth2.rfc7009 import RevocationEndpoint as _RevocationEndpoint
from authlib.oauth2.rfc7636 import CodeChallenge
from authlib.oauth2.rfc9207 import IssuerParameter as _IssuerParameter
from flask import Blueprint, abort, jsonify, render_template, request
from flask_login import current_user
from sqlalchemy.dialects.postgresql import insert

from redash import settings
from redash.authentication import (
    api_key_load_user_from_request,
    hmac_load_user_from_request,
    login_manager,
)
from redash.authentication.oauth_client_metadata import (
    get_client_metadata,
    is_client_metadata_url,
)
from redash.authentication.oauth_resource import (
    ACCESS_TOKEN_PREFIX,
    RESOURCE_METADATA_PATH,
    get_api_resource,
    get_issuer,
)
from redash.authentication.org_resolving import current_org
from redash.handlers.base import org_scoped_rule, record_event
from redash.models import db
from redash.models.oauth import (
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    hash_secret,
    is_loopback_redirect_uri,
)
from redash.security import csrf, talisman
from redash.utils import utcnow

REFRESH_TOKEN_PREFIX = "redash_ort_"
AUTHORIZATION_CODE_LIFETIME = timedelta(minutes=5)

METADATA_PATH = "/.well-known/oauth-authorization-server"

# Doesn't build on the CONTENT_SECURITY_POLICY setting, which might allow other sites to frame
# Redash: a framed consent page can trick users into approving a client.
CONSENT_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
)


class InvalidTargetError(OAuth2Error):
    error = "invalid_target"
    description = "The requested resource is invalid or unknown"


def get_requested_resource(oauth_request):
    """The resource a client asked for, or None if it didn't ask for a specific one."""
    values = oauth_request.payload.datalist.get("resource", [])
    if not values:
        return None
    resource = values[0].rstrip("/")
    if len(values) > 1 or resource != get_api_resource(current_org):
        raise InvalidTargetError()
    return resource


def query_client(client_id):
    org = current_org._get_current_object()
    # Only looks up the details of these clients when a signed in user is asked to approve one, so
    # that others can't make Redash send requests.
    if request.endpoint == "oauth_server.authorize" and is_client_metadata_url(client_id):
        return get_client_from_metadata(client_id, org)
    return OAuthClient.get_enabled(client_id, org)


def get_client_from_metadata(client_id, org):
    client = OAuthClient.query.filter(OAuthClient.org == org, OAuthClient.client_id == client_id).one_or_none()
    if client is None:
        # Only saved once a user approves it.
        client = OAuthClient(org=org, client_id=client_id, scopes=list(settings.OAUTH_SERVER_SCOPES))
    elif client.disabled_at is not None:
        return None
    metadata = get_client_metadata(client_id)
    client.name = metadata["name"]
    client.redirect_uris = metadata["redirect_uris"]
    return client


def save_client(client):
    """Returns the saved client, which is another one if someone else approved it at the same time."""
    if client.id is not None:
        return client
    values = {name: getattr(client, name) for name in ("client_id", "name", "redirect_uris", "scopes")}
    db.session.execute(insert(OAuthClient).values(org_id=client.org.id, **values).on_conflict_do_nothing())
    return OAuthClient.query.filter(OAuthClient.org == client.org, OAuthClient.client_id == client.client_id).one()


def save_token(token, oauth_request):
    source = oauth_request.authorization_code or oauth_request.refresh_token
    now = utcnow()
    db.session.add(
        OAuthToken(
            grant=source.grant,
            scopes=token["scope"].split(),
            access_token_hash=hash_secret(token["access_token"]),
            access_expires_at=now + timedelta(seconds=token["expires_in"]),
            refresh_token_hash=hash_secret(token["refresh_token"]),
            refresh_expires_at=now + timedelta(seconds=settings.OAUTH_SERVER_REFRESH_TOKEN_LIFETIME),
        )
    )


class RedashOAuth2Request(OAuth2Request):
    def __init__(self, flask_request):
        # Authlib rejects requests that aren't secure. Behind a proxy the request can look like
        # plain HTTP, so use the public address, which is checked when the server starts.
        uri = settings.HOST.rstrip("/") + flask_request.full_path
        super().__init__(method=flask_request.method, uri=uri, headers=flask_request.headers)
        self.payload = FlaskOAuth2Payload(flask_request)
        self._flask_request = flask_request

    @property
    def args(self):
        return self._flask_request.args

    @property
    def form(self):
        return self._flask_request.form


class Server(AuthorizationServer):
    def create_oauth2_request(self, _):
        return RedashOAuth2Request(request)


class RequiredS256CodeChallenge(CodeChallenge):
    SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]

    def validate_code_challenge(self, grant, redirect_uri):
        data = grant.request.payload.data
        # Authlib only insists on PKCE for public clients, and treats a missing method as "plain".
        if not data.get("code_challenge"):
            raise InvalidRequestError("Missing 'code_challenge'")
        if data.get("code_challenge_method") != "S256":
            raise InvalidRequestError("'code_challenge_method' must be S256")
        super().validate_code_challenge(grant, redirect_uri)


class AuthorizationCodeGrant(grants.AuthorizationCodeGrant):
    TOKEN_ENDPOINT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]

    @staticmethod
    def validate_authorization_redirect_uri(oauth_request, client):
        redirect_uri = oauth_request.payload.redirect_uri
        # Unlike Authlib's version, doesn't repeat the URI in the error: that fails when the URI
        # has characters which aren't allowed there.
        if not redirect_uri:
            raise InvalidRequestError("Missing 'redirect_uri' in request.")
        if not client.check_redirect_uri(redirect_uri):
            raise InvalidRequestError("The redirect URI is not registered for this client.")
        return redirect_uri

    def validate_authorization_request(self):
        redirect_uri = super().validate_authorization_request()
        try:
            get_requested_resource(self.request)
        except OAuth2Error as error:
            error.redirect_uri = redirect_uri
            raise
        return redirect_uri

    def save_authorization_code(self, code, oauth_request):
        grant = OAuthGrant(
            client=oauth_request.client,
            user=oauth_request.user,
            scopes=oauth_request.scope.split(),
            resource=get_requested_resource(oauth_request) or get_api_resource(current_org),
        )
        db.session.add(
            OAuthAuthorizationCode(
                grant=grant,
                code_hash=hash_secret(code),
                redirect_uri=oauth_request.payload.redirect_uri,
                code_challenge=oauth_request.payload.data["code_challenge"],
                expires_at=utcnow() + AUTHORIZATION_CODE_LIFETIME,
            )
        )
        db.session.commit()

    def query_authorization_code(self, code, client):
        authorization_code = OAuthAuthorizationCode.lock(code, client)
        if authorization_code is None:
            return None
        if authorization_code.used_at is not None:
            # Someone else might have the code, and there's no telling who used it first.
            authorization_code.grant.revoke()
            db.session.commit()
            return None
        if authorization_code.expires_at <= utcnow() or not authorization_code.grant.is_active:
            return None

        resource = get_requested_resource(self.request)
        if resource and resource != authorization_code.grant.resource:
            raise InvalidTargetError()
        return authorization_code

    def authenticate_user(self, authorization_code):
        return authorization_code.grant.user

    def delete_authorization_code(self, authorization_code):
        authorization_code.used_at = utcnow()
        # Also saves the new token, so that a code is never used up without a token to show for it.
        db.session.commit()


class RefreshTokenGrant(grants.RefreshTokenGrant):
    TOKEN_ENDPOINT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]
    INCLUDE_NEW_REFRESH_TOKEN = True

    def authenticate_refresh_token(self, refresh_token):
        token = OAuthToken.lock_refresh_token(refresh_token, self.request.client)
        if token is None:
            return None
        if token.refresh_used_at is not None:
            # Either the client or a thief has a newer token, and there's no telling which.
            token.grant.revoke()
            db.session.commit()
            return None
        if token.refresh_expires_at <= utcnow() or not token.grant.is_active:
            return None

        resource = get_requested_resource(self.request)
        if resource and resource != token.grant.resource:
            raise InvalidTargetError()
        return token

    def authenticate_user(self, token):
        return token.grant.user

    def revoke_old_credential(self, token):
        token.refresh_used_at = utcnow()
        db.session.commit()


class RevocationEndpoint(_RevocationEndpoint):
    CLIENT_AUTH_METHODS = ["none", "client_secret_basic", "client_secret_post"]

    def query_token(self, token_string, token_type_hint):
        # Tokens tell their own type, so there's no need for the hint.
        if token_string.startswith(REFRESH_TOKEN_PREFIX):
            return OAuthToken.get_by_refresh_token(token_string)
        return OAuthToken.get_by_access_token(token_string)

    def revoke_token(self, token, oauth_request):
        if oauth_request.form["token"].startswith(REFRESH_TOKEN_PREFIX):
            token.grant.revoke()
        else:
            token.access_expires_at = utcnow()
        db.session.commit()


class IssuerParameter(_IssuerParameter):
    def get_issuer(self):
        return get_issuer(current_org)


def create_server(app):
    server = Server(app, query_client=query_client, save_token=save_token)
    server.scopes_supported = list(settings.OAUTH_SERVER_SCOPES)
    server.register_token_generator(
        "default",
        BearerTokenGenerator(
            lambda **kwargs: ACCESS_TOKEN_PREFIX + secrets.token_urlsafe(32),
            lambda **kwargs: REFRESH_TOKEN_PREFIX + secrets.token_urlsafe(32),
            lambda client, grant_type: settings.OAUTH_SERVER_ACCESS_TOKEN_LIFETIME,
        ),
    )
    server.register_grant(AuthorizationCodeGrant, [RequiredS256CodeChallenge(required=True)])
    server.register_grant(RefreshTokenGrant)
    server.register_endpoint(RevocationEndpoint)
    server.register_extension(IssuerParameter())
    return server


def check_settings():
    parts = urlsplit(settings.HOST)
    # Accessing the port validates it.
    parts.port
    if (
        not is_secure_transport(settings.HOST)
        or not parts.hostname
        or "@" in parts.netloc
        or parts.path.strip("/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError(
            "REDASH_OAUTH_SERVER_ENABLED requires REDASH_HOST to be the public address of Redash: "
            "https://redash.example.com, or http://localhost for development."
        )
    if settings.OAUTH_SERVER_ACCESS_TOKEN_LIFETIME <= 0 or settings.OAUTH_SERVER_REFRESH_TOKEN_LIFETIME <= 0:
        raise ValueError("The lifetimes of OAuth tokens must be positive.")


def is_authenticated_by_credentials():
    """Whether the request is made with an API key or a signed URL, instead of by a signed in user."""
    if api_key_load_user_from_request(request) is not None:
        return True
    return settings.AUTH_TYPE != "api_key" and hmac_load_user_from_request(request) is not None


def render_error(error):
    message = error.description or "The application sent an invalid authorization request."
    return render_template("error.html", error_message=message), 400


def render_consent_page(grant, user):
    return render_template(
        "oauth_authorize.html",
        client=grant.client,
        client_host=urlsplit(grant.client.client_id).netloc if grant.client.is_self_described else None,
        user=user,
        account=current_org.name if settings.MULTI_ORG else "Redash",
        scopes=[settings.OAUTH_SERVER_SCOPES[scope] for scope in grant.request.scope.split()],
        redirect_host=urlsplit(grant.redirect_uri).netloc,
        is_local=is_loopback_redirect_uri(grant.redirect_uri),
    )


def record_decision(grant, user, approved):
    record_event(
        current_org,
        user,
        {
            "action": "authorize" if approved else "deny",
            "object_type": "oauth_client",
            "object_id": grant.client.id,
            "client_id": grant.client.client_id,
            "client_name": grant.client.name,
            "scopes": grant.request.scope,
        },
    )


def handle_authorization_request(server):
    # An API key shouldn't be enough to approve a client on the user's behalf.
    if is_authenticated_by_credentials():
        abort(403)
    if not current_user.is_authenticated or current_user.is_disabled:
        return login_manager.unauthorized()

    user = current_user._get_current_object()
    try:
        grant = server.get_consent_grant(end_user=user)
    except OAuth2Error as error:
        if not error.redirect_uri:
            return render_error(error)
        response = server.handle_error_response(None, error)
        IssuerParameter().add_issuer_parameter(server, response)
        return response
    except ValueError:
        # Authlib fails to describe invalid parameters that have special characters.
        return render_error(InvalidRequestError())

    if request.method == "GET":
        return render_consent_page(grant, user)

    # This form gives access to the user's account, so it always needs a valid token.
    csrf.protect()
    approved = request.form.get("decision") == "allow"
    if approved:
        grant.request.client = save_client(grant.client)
    response = server.create_authorization_response(grant_user=user if approved else None, grant=grant)
    record_decision(grant, user, approved)
    return response


def create_oauth_server_blueprint(app):
    if not settings.OAUTH_SERVER_ENABLED:
        return None

    check_settings()
    server = create_server(app)
    blueprint = Blueprint("oauth_server", __name__)

    @blueprint.before_request
    def require_org():
        # noinspection PyComparisonWithNone
        if current_org == None:  # noqa: E711
            abort(404)

    @blueprint.after_request
    def prevent_caching(response):
        if request.endpoint not in ("oauth_server.metadata", "oauth_server.resource_metadata"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # With multiple organizations each of them is an issuer with its own path, which goes after
    # the well-known part.
    @blueprint.route(METADATA_PATH + ("/<org_slug>" if settings.MULTI_ORG else ""), methods=["GET"])
    def metadata(org_slug=None):
        issuer = get_issuer(current_org)
        client_auth_methods = AuthorizationCodeGrant.TOKEN_ENDPOINT_AUTH_METHODS
        return jsonify(
            {
                "issuer": issuer,
                "authorization_endpoint": f"{issuer}/oauth/authorize",
                "token_endpoint": f"{issuer}/oauth/token",
                "revocation_endpoint": f"{issuer}/oauth/revoke",
                "scopes_supported": list(settings.OAUTH_SERVER_SCOPES),
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": client_auth_methods,
                "revocation_endpoint_auth_methods_supported": client_auth_methods,
                "authorization_response_iss_parameter_supported": True,
                "client_id_metadata_document_supported": True,
            }
        )

    @blueprint.route(RESOURCE_METADATA_PATH + org_scoped_rule("/api"), methods=["GET"])
    def resource_metadata(org_slug=None):
        return jsonify(
            {
                "resource": get_api_resource(current_org),
                "authorization_servers": [get_issuer(current_org)],
                "scopes_supported": list(settings.OAUTH_SERVER_SCOPES),
                "bearer_methods_supported": ["header"],
            }
        )

    @blueprint.route(org_scoped_rule("/oauth/authorize"), methods=["GET", "POST"])
    @talisman(frame_options="DENY", content_security_policy=CONSENT_CONTENT_SECURITY_POLICY)
    def authorize(org_slug=None):
        return handle_authorization_request(server)

    @csrf.exempt
    @blueprint.route(org_scoped_rule("/oauth/token"), methods=["POST"])
    def token(org_slug=None):
        return server.create_token_response()

    @csrf.exempt
    @blueprint.route(org_scoped_rule("/oauth/revoke"), methods=["POST"])
    def revoke(org_slug=None):
        return server.create_endpoint_response(RevocationEndpoint.ENDPOINT_NAME)

    return blueprint
