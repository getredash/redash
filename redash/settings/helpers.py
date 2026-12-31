import ipaddress
import os
from urllib.parse import urlparse, urlsplit, urlunparse


def fix_assets_path(path):
    fullpath = os.path.join(os.path.dirname(__file__), "../", path)
    return fullpath


def array_from_string(s):
    array = s.split(",")
    if "" in array:
        array.remove("")

    return array


def set_from_string(s):
    return set(array_from_string(s))


def parse_boolean(s):
    """Takes a string and returns the equivalent as a boolean value."""
    s = s.strip().lower()
    if s in ("yes", "true", "on", "1"):
        return True
    elif s in ("no", "false", "off", "0", "none"):
        return False
    else:
        raise ValueError("Invalid boolean value %r" % s)


def is_loopback(hostname):
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def is_secure_public_address(url):
    """Whether it's only an HTTPS address, or an HTTP one for the same computer, without a path."""
    try:
        parts = urlsplit(url)
        # Accessing the port validates it.
        parts.port
    except ValueError:
        return False
    return (
        # Not Authlib's is_secure_transport, which AUTHLIB_INSECURE_TRANSPORT turns off.
        bool(parts.hostname)
        and (parts.scheme == "https" or (parts.scheme == "http" and is_loopback(parts.hostname)))
        and "@" not in parts.netloc
        and not parts.path.strip("/")
        and not parts.query
        and not parts.fragment
    )


def cast_int_or_default(val, default=None):
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def int_or_none(value):
    if value is None:
        return value

    return int(value)


def parse_samesite(value, secure):
    """Normalize a SameSite cookie setting; an empty value means no SameSite attribute."""
    if not value:
        return None

    samesite = value.capitalize()
    if samesite not in ("Lax", "Strict", "None"):
        raise ValueError(f"Invalid SameSite value {value!r}. Use Lax, Strict or None.")
    if samesite == "None" and not secure:
        # Browsers reject SameSite=None cookies that aren't Secure.
        raise ValueError("SameSite=None requires the cookie to be secure.")
    return samesite


def add_decode_responses_to_redis_url(url):
    """Make sure that the Redis URL includes the `decode_responses` option."""
    parsed = urlparse(url)

    query = "decode_responses=True"
    if parsed.query and "decode_responses" not in parsed.query:
        query = "{}&{}".format(parsed.query, query)
    elif "decode_responses" in parsed.query:
        query = parsed.query

    return urlunparse(
        [
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            query,
            parsed.fragment,
        ]
    )
