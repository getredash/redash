"""OAuth clients that identify themselves with the URL of a document that describes them.

This lets applications connect without being registered first (OAuth Client ID Metadata Document,
draft-ietf-oauth-client-id-metadata-document). Nothing in the document is verified, other than
that whoever controls the URL published it.
"""

import logging
import time
import unicodedata
from urllib.parse import urlsplit

from authlib.oauth2 import OAuth2Error
from requests import RequestException

from redash import redis_connection
from redash.models.oauth import validate_redirect_uri
from redash.utils import json_dumps, json_loads
from redash.utils.requests_session import (
    ConfiguredSession,
    UnacceptableAddressException,
)

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2000
MAX_NAME_LENGTH = 100
MAX_DOCUMENT_SIZE = 10 * 1024
TIMEOUT = 5
CACHE_TTL = 60 * 60


class ClientMetadataError(OAuth2Error):
    """Shown to the user, as there's no trusted address to send them back to."""

    error = "invalid_client"
    description = "Redash couldn't load valid details about this application from its address."


class InvalidDocument(Exception):
    pass


def is_client_metadata_url(client_id):
    if len(client_id) > MAX_URL_LENGTH or not client_id.startswith("https://") or not client_id.isascii():
        return False
    if not client_id.isprintable() or any(c in client_id for c in " \\#"):
        return False
    try:
        parts = urlsplit(client_id)
        # Accessing the port validates it.
        parts.port
    except ValueError:
        return False
    if not parts.hostname or "@" in parts.netloc or not parts.path:
        return False
    return not {".", ".."} & set(parts.path.lower().replace("%2e", ".").split("/"))


def _fetch(url):
    deadline = time.monotonic() + TIMEOUT
    # A new session each time, so that it doesn't keep cookies.
    with ConfiguredSession() as session:
        with session.get(
            url,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            timeout=TIMEOUT,
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.status_code != 200:
                raise InvalidDocument(f"status code {response.status_code}")
            content = b""
            # One byte at a time from a buffered response, so that a slow one can't take forever.
            for chunk in response.iter_content(1):
                content += chunk
                if len(content) > MAX_DOCUMENT_SIZE:
                    raise InvalidDocument("too large")
                if time.monotonic() > deadline:
                    raise InvalidDocument("too slow")
            return content


def _clean_name(name, url):
    if isinstance(name, str):
        # Without invisible characters, some of which can change how the text around them looks.
        name = "".join(c if unicodedata.category(c)[0] != "C" else " " for c in name)
        name = " ".join(name.split())[:MAX_NAME_LENGTH].strip()
        if name:
            return name
    return urlsplit(url).hostname


def _is_supported_redirect_uri(uri):
    try:
        validate_redirect_uri(uri)
    except (ValueError, TypeError, AttributeError):
        return False
    return True


def parse_client_metadata(url, content):
    try:
        document = json_loads(content)
    except (ValueError, RecursionError):
        raise InvalidDocument("not JSON")
    if not isinstance(document, dict):
        raise InvalidDocument("not an object")
    if document.get("client_id") != url:
        raise InvalidDocument("client_id is different than the URL")
    if "client_secret" in document:
        raise InvalidDocument("has a secret")

    # There's no secret to share with these clients, and signed assertions aren't supported.
    method = document.get("token_endpoint_auth_method", "none")
    other_methods = document.get("token_endpoint_auth_methods_supported")
    if method != "none" and not (isinstance(other_methods, list) and "none" in other_methods):
        raise InvalidDocument("unsupported token_endpoint_auth_method")

    redirect_uris = document.get("redirect_uris")
    if not isinstance(redirect_uris, list):
        raise InvalidDocument("no redirect_uris")
    # A client can have other ones too, such as custom schemes, for use elsewhere.
    redirect_uris = [uri for uri in redirect_uris if isinstance(uri, str) and _is_supported_redirect_uri(uri)]
    if not redirect_uris:
        raise InvalidDocument("no supported redirect_uris")

    return {"name": _clean_name(document.get("client_name"), url), "redirect_uris": redirect_uris}


def get_client_metadata(url):
    """The name and redirect URIs of the client. Raises ClientMetadataError when they can't be loaded."""
    key = f"oauth_client_metadata:{url}"
    cached = redis_connection.get(key)
    if cached:
        return json_loads(cached)

    try:
        metadata = parse_client_metadata(url, _fetch(url))
    except (InvalidDocument, RequestException, UnacceptableAddressException, OSError) as e:
        logger.warning("Failed loading OAuth client metadata from %r: %s", url, e)
        raise ClientMetadataError()

    redis_connection.set(key, json_dumps(metadata), ex=CACHE_TTL)
    return metadata
