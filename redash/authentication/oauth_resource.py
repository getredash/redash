"""Access to the Redash API with OAuth access tokens (Redash as the resource server).

The oauth_server module issues these tokens. Implements bearer tokens (RFC 6750) and protected
resource metadata (RFC 9728).
"""

import re

from flask import g, has_request_context, jsonify, request
from werkzeug.exceptions import HTTPException

from redash import settings
from redash.authentication import login_manager
from redash.authentication.org_resolving import current_org
from redash.models.oauth import OAuthToken

ACCESS_TOKEN_PREFIX = "redash_oat_"
RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"

READ = ("read",)
EXECUTE = ("execute",)
WRITE = ("write",)

# The scopes that give access to each endpoint, where any one of them is enough. Endpoints and
# methods that aren't listed don't accept OAuth tokens at all: administration, API keys, sharing,
# and anything new until it's added here.
#
# Scopes only limit what a token can do. The user's own permissions always apply too.
ENDPOINT_SCOPES = {
    "alerts": {"GET": READ, "POST": WRITE},
    "alert": {"GET": READ, "POST": WRITE, "DELETE": WRITE},
    "alert_eval": {"POST": WRITE},
    "alert_mute": {"POST": WRITE, "DELETE": WRITE},
    "alert_subscriptions": {"GET": READ, "POST": WRITE},
    "alert_subscription": {"DELETE": WRITE},
    "dashboards": {"GET": READ, "POST": WRITE},
    "dashboard": {"GET": READ, "POST": WRITE, "DELETE": WRITE},
    "dashboard_favorite": {"POST": WRITE, "DELETE": WRITE},
    "dashboard_favorites": {"GET": READ},
    "dashboard_fork": {"POST": WRITE},
    "dashboard_tags": {"GET": READ},
    "my_dashboards": {"GET": READ},
    "widgets": {"POST": WRITE},
    "widget": {"POST": WRITE, "DELETE": WRITE},
    "data_sources": {"GET": READ},
    "datasourceschemaresource": {"GET": READ},
    "databricksdatabaselistresource": {"GET": READ},
    "databricksschemaresource": {"GET": READ},
    "databrickstablecolumnlistresource": {"GET": READ},
    "queries": {"GET": READ, "POST": WRITE},
    "query": {"GET": READ, "POST": WRITE, "DELETE": WRITE},
    "queries_archive": {"GET": READ},
    "queries_search": {"GET": READ},
    "query_favorite": {"POST": WRITE, "DELETE": WRITE},
    "query_favorites": {"GET": READ},
    "query_fork": {"POST": WRITE},
    "query_tags": {"GET": READ},
    "my_queries": {"GET": READ},
    "recent_queries": {"GET": READ},
    "redash.format_sql_query": {"POST": READ},
    "query_snippets": {"GET": READ},
    "query_snippet": {"GET": READ},
    "visualizations": {"POST": WRITE},
    "visualization": {"POST": WRITE, "DELETE": WRITE},
    "query_refresh": {"POST": EXECUTE},
    "query_results": {"POST": EXECUTE},
    "query_result": {"GET": READ, "POST": EXECUTE},
    "query_result_dropdown": {"GET": READ},
    "query_result_dropdowns": {"GET": READ},
    # Lets applications show which account they're connected to.
    "current_user": {"GET": READ + EXECUTE + WRITE},
    # Both running a query and loading a schema start a job.
    "job": {"GET": READ + EXECUTE, "DELETE": EXECUTE},
}

# These have their own ways to authenticate clients. A client might still send its expired access
# token along when it asks for a new one.
TOKENS_IGNORED_ENDPOINTS = {
    "oauth_server.metadata",
    "oauth_server.resource_metadata",
    "oauth_server.token",
    "oauth_server.revoke",
}


def get_issuer(org):
    host = settings.HOST.rstrip("/")
    return f"{host}/{org.slug}" if settings.MULTI_ORG else host


def get_api_resource(org):
    """Identifies the Redash API as the audience of a token."""
    return f"{get_issuer(org)}/api"


def get_api_resource_metadata_url(org):
    # The well-known part goes before the resource's own path.
    host = settings.HOST.rstrip("/")
    return host + RESOURCE_METADATA_PATH + get_api_resource(org)[len(host) :]


def get_current_token():
    """The OAuth token that authenticated the current request, if there is one."""
    return g.get("oauth_token") if has_request_context() else None


def is_oauth_request():
    return get_current_token() is not None


def _error_response(status_code, message, **challenge):
    response = jsonify({"message": message})
    response.status_code = status_code
    if challenge:
        # noinspection PyComparisonWithNone
        if current_org != None:  # noqa: E711
            challenge["resource_metadata"] = get_api_resource_metadata_url(current_org)
        params = ", ".join(f'{name}="{value}"' for name, value in challenge.items())
        response.headers["WWW-Authenticate"] = f"Bearer {params}"
    return response


def _insufficient_scope_response(scope):
    return _error_response(403, f"This requires the '{scope}' scope.", error="insufficient_scope", scope=scope)


def require_scope(scope):
    """For actions that need another scope than the rest of their endpoint. Only affects OAuth requests."""
    token = get_current_token()
    if token is not None and scope not in token.scopes:
        raise HTTPException(response=_insufficient_scope_response(scope))


def _get_access_token_from_request():
    # Tokens are only accepted in this header, and never in the URL, which ends up in logs.
    match = re.fullmatch(r"bearer +(\S+)\s*", request.headers.get("Authorization", ""), re.IGNORECASE)
    if match and match[1].startswith(ACCESS_TOKEN_PREFIX):
        return match[1]
    return None


def has_oauth_credentials():
    """Whether the request has credentials that only the OAuth server knows how to check."""
    return settings.OAUTH_SERVER_ENABLED and (
        request.endpoint in TOKENS_IGNORED_ENDPOINTS or _get_access_token_from_request() is not None
    )


def _find_valid_token(access_token):
    # noinspection PyComparisonWithNone
    if current_org == None:  # noqa: E711
        return None
    token = OAuthToken.get_by_access_token(access_token)
    if token is None or not token.is_access_token_valid:
        return None
    if token.grant.client.org_id != current_org.id or token.grant.user.org_id != current_org.id:
        return None
    if token.grant.resource != get_api_resource(current_org):
        return None
    return token


def authenticate_oauth_request():
    """Sign in the user of the request's access token, or respond with an error.

    There's no falling back to a session or an API key: a request that has an access token never
    gets more access than the token allows.
    """
    access_token = _get_access_token_from_request()
    if access_token is None or request.endpoint is None or request.endpoint in TOKENS_IGNORED_ENDPOINTS:
        return None

    token = _find_valid_token(access_token)
    if token is None:
        return _error_response(401, "The access token is invalid or has expired.", error="invalid_token")

    method = "GET" if request.method in ("HEAD", "OPTIONS") else request.method
    scopes = ENDPOINT_SCOPES.get(request.endpoint, {}).get(method)
    if scopes is None:
        return _error_response(403, "This isn't available with an OAuth access token.")
    if not set(scopes) & set(token.scopes):
        return _insufficient_scope_response(scopes[0])

    g.oauth_token = token
    # Only for this request: unlike login_user, it doesn't create a session.
    login_manager._update_request_context_with_user(token.grant.user)
    return None


def init_app(app):
    if settings.OAUTH_SERVER_ENABLED:
        app.before_request(authenticate_oauth_request)
