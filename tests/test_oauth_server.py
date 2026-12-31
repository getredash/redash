import base64
import hashlib
import os
import subprocess
import sys
import threading
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

from click.testing import CliRunner
from sqlalchemy import inspect

from redash import settings
from redash.authentication.oauth_server import check_settings
from redash.cli import manager
from redash.models import db
from redash.models.oauth import (
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthGrant,
    OAuthToken,
    delete_expired_oauth_data,
    hash_secret,
    redirect_uri_matches,
    validate_redirect_uri,
)
from redash.settings.helpers import is_secure_public_address
from redash.utils import utcnow
from tests import BaseTestCase, authenticate_request
from tests.test_migrations import run_migration

HOST = "https://redash.example.com"
REDIRECT_URI = "https://client.example.com/callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()


class OAuthServerTestCase(BaseTestCase):
    def setUp(self):
        # The blueprint is only registered when it's enabled as the app is created.
        for name, value in (("OAUTH_SERVER_ENABLED", True), ("HOST", HOST)):
            patcher = patch.object(settings, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()
        self.issuer = f"{HOST}/{self.factory.org.slug}"
        self.oauth_client = self.create_client()

    def create_client(self, secret=None, **kwargs):
        args = {
            "org": self.factory.org,
            "client_id": "client-id",
            "name": "Test Client",
            "redirect_uris": [REDIRECT_URI],
            "scopes": list(settings.OAUTH_SERVER_SCOPES),
            "client_secret_hash": hash_secret(secret) if secret else None,
        }
        args.update(kwargs)
        client = OAuthClient(**args)
        db.session.add(client)
        db.session.commit()
        return client

    def path(self, path, **params):
        path = f"/{self.factory.org.slug}{path}"
        params = {k: v for k, v in params.items() if v is not None}
        return f"{path}?{urlencode(params, doseq=True)}" if params else path

    def authorize_path(self, **overrides):
        params = {
            "response_type": "code",
            "client_id": "client-id",
            "redirect_uri": REDIRECT_URI,
            "scope": "read execute",
            "state": "some-state",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
        }
        params.update(overrides)
        return self.path("/oauth/authorize", **params)

    def sign_in(self, user=None):
        authenticate_request(self.client, user or self.factory.user)

    def submit(self, decision="allow", **overrides):
        """Open the consent page and submit its form."""
        path = self.authorize_path(**overrides)
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200, page.text)
        csrf_token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
        return self.client.post(path, data={"csrf_token": csrf_token, "decision": decision})

    def redirect_params(self, response, redirect_uri=REDIRECT_URI):
        self.assertEqual(response.status_code, 302, response.text)
        self.assertTrue(response.location.startswith(redirect_uri + "?"), response.location)
        return {k: v[0] for k, v in parse_qs(urlsplit(response.location).query).items()}

    def get_code(self, **overrides):
        self.sign_in()
        return self.redirect_params(self.submit(**overrides), overrides.get("redirect_uri", REDIRECT_URI))["code"]

    def request_token(self, headers=None, client=None, **params):
        data = {"client_id": "client-id", **params}
        data = {k: v for k, v in data.items() if v is not None}
        return (client or self.client).post(self.path("/oauth/token"), data=data, headers=headers)

    def redeem(self, code, **overrides):
        params = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": VERIFIER,
            **overrides,
        }
        return self.request_token(**params)

    def refresh(self, refresh_token, **params):
        return self.request_token(grant_type="refresh_token", refresh_token=refresh_token, **params)

    def get_tokens(self, **overrides):
        response = self.redeem(self.get_code(**overrides))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json

    def assertSameURL(self, actual, expected):
        """Compare the path and parameters, as the same parameters can be encoded in different ways."""
        actual, expected = urlsplit(actual), urlsplit(expected)
        self.assertEqual(actual.path, expected.path)
        self.assertEqual(parse_qs(actual.query), parse_qs(expected.query))

    def assertOAuthError(self, response, error, status_code=400):
        self.assertEqual((response.status_code, response.json["error"]), (status_code, error))


class TestDisabled(BaseTestCase):
    def setUp(self):
        patcher = patch.object(settings, "OAUTH_SERVER_ENABLED", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def test_not_registered(self):
        self.assertNotIn("oauth_server", self.app.blueprints)


class TestCheckSettings(BaseTestCase):
    def test_host(self):
        for host in ("https://redash.example.com", "https://redash.example.com/", "http://localhost:5001"):
            with patch.object(settings, "HOST", host):
                check_settings()
        for host in ("", "redash.example.com", "http://redash.example.com", "https://example.com/redash"):
            with patch.object(settings, "HOST", host), self.assertRaises(ValueError):
                check_settings()
        for host in ("https://", "https://:443", "https://redash.example.com:port", "https://user@example.com"):
            with patch.object(settings, "HOST", host), self.assertRaises(ValueError, msg=host):
                check_settings()

    def test_insecure_transport_setting_doesnt_allow_other_hosts(self):
        # Signing in with OIDC over HTTP needs this setting. It mustn't turn on the OAuth server over HTTP as well.
        with patch.dict(os.environ, {"AUTHLIB_INSECURE_TRANSPORT": "1"}):
            for host in ("", "https://", "https://:443", "http://redash.example.com", "http://192.168.1.2:5000"):
                self.assertFalse(is_secure_public_address(host), host)
            for host in (HOST, "http://localhost:5001", "http://127.0.0.1:5001", "http://[::1]:5001"):
                self.assertTrue(is_secure_public_address(host), host)

    def test_enabled_by_default_with_a_suitable_host(self):
        for host, enabled, expected in (
            (HOST, None, "True"),
            (HOST, "", "True"),
            (HOST, "false", "False"),
            (None, None, "False"),
            ("http://redash.example.com", None, "False"),
            # Fails to start, as the setting asks for something that can't work.
            ("http://redash.example.com", "true", "True"),
        ):
            env = {k: v for k, v in os.environ.items() if k not in ("REDASH_HOST", "REDASH_OAUTH_SERVER_ENABLED")}
            env.update(
                {k: v for k, v in (("REDASH_HOST", host), ("REDASH_OAUTH_SERVER_ENABLED", enabled)) if v is not None}
            )
            code = "from redash import settings; print(settings.OAUTH_SERVER_ENABLED)"
            output = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)
            self.assertEqual(output.splitlines()[-1], expected, (host, enabled))

    def test_lifetimes(self):
        for name in ("OAUTH_SERVER_ACCESS_TOKEN_LIFETIME", "OAUTH_SERVER_REFRESH_TOKEN_LIFETIME"):
            with patch.object(settings, "HOST", HOST), patch.object(settings, name, 0):
                with self.assertRaises(ValueError):
                    check_settings()


class TestRedirectURIs(BaseTestCase):
    def test_validation(self):
        for uri in (REDIRECT_URI, "http://localhost/callback", "http://127.0.0.1:1234/", "http://[::1]/callback"):
            validate_redirect_uri(uri)
        for uri in (
            "http://client.example.com/callback",
            "https://client.example.com/callback#fragment",
            "https://user@client.example.com/callback",
            "https://client.example.com:port/callback",
            "https://client.example.com\\@evil.example.com/",
            "javascript:alert(1)",
            "/callback",
            "",
        ):
            with self.assertRaises(ValueError, msg=uri):
                validate_redirect_uri(uri)

    def test_loopback_port_is_ignored(self):
        for registered in ("http://localhost/callback", "http://localhost:3000/callback"):
            self.assertTrue(redirect_uri_matches(registered, "http://localhost:51234/callback"))
            self.assertTrue(redirect_uri_matches(registered, "http://localhost/callback"))
        self.assertTrue(redirect_uri_matches("http://[::1]/callback", "http://[::1]:51234/callback"))
        self.assertTrue(redirect_uri_matches("HTTP://localhost/callback", "HTTP://localhost:51234/callback"))
        self.assertFalse(redirect_uri_matches("HTTP://localhost/callback", "http://localhost:51234/other"))

    def test_everything_else_has_to_match(self):
        for requested in (
            "http://localhost:51234/other",
            "http://localhost:51234/callback?a=b",
            "http://127.0.0.1:51234/callback",
            "https://localhost:51234/callback",
            "http://localhost:51234@evil.example.com/callback",
            "http://localhost.evil.example.com/callback",
            "http://localhost:51234/callback\n",
        ):
            self.assertFalse(redirect_uri_matches("http://localhost/callback", requested), requested)
        self.assertFalse(redirect_uri_matches(REDIRECT_URI, "https://client.example.com:8443/callback"))


class TestMetadata(OAuthServerTestCase):
    def test_metadata(self):
        response = self.client.get(f"/.well-known/oauth-authorization-server/{self.factory.org.slug}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["issuer"], self.issuer)
        self.assertEqual(response.json["token_endpoint"], f"{self.issuer}/oauth/token")
        self.assertEqual(response.json["code_challenge_methods_supported"], ["S256"])
        self.assertIs(response.json["client_id_metadata_document_supported"], True)

    def test_ignores_host_header(self):
        response = self.client.get(
            f"/.well-known/oauth-authorization-server/{self.factory.org.slug}", headers={"Host": "evil.example.com"}
        )
        self.assertEqual(response.json["issuer"], self.issuer)

    def test_unknown_org(self):
        self.assertEqual(self.client.get("/.well-known/oauth-authorization-server/nope").status_code, 404)


class TestAuthorize(OAuthServerTestCase):
    def test_requires_login_and_keeps_request(self):
        path = self.authorize_path()
        response = self.client.get(path)

        self.assertEqual(response.status_code, 302)
        login = urlsplit(response.location)
        self.assertEqual(login.path, self.path("/login"))
        self.assertSameURL(parse_qs(login.query)["next"][0], path)

    def test_continues_after_login(self):
        user = self.factory.create_user()
        user.hash_password("password")
        db.session.commit()
        path = self.authorize_path(state="a&b=c+d #%25é")

        login = self.client.get(path).location
        response = self.client.post(login, data={"email": user.email, "password": "password"})

        self.assertSameURL(response.location, path)
        self.assertEqual(self.client.get(response.location).status_code, 200)

    def test_consent_page(self):
        self.sign_in()
        response = self.client.get(self.authorize_path())

        self.assertIn("Test Client", response.text)
        self.assertIn("client.example.com", response.text)
        self.assertIn(settings.OAUTH_SERVER_SCOPES["execute"], response.text)
        self.assertNotIn(settings.OAUTH_SERVER_SCOPES["write"], response.text)
        self.assertNotIn("application on this computer", response.text)
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(OAuthGrant.query.count(), 0)

    def test_client_name_is_escaped(self):
        self.oauth_client.name = "<script>alert(1)</script>"
        db.session.commit()
        self.sign_in()
        self.assertNotIn("<script>alert(1)", self.client.get(self.authorize_path()).text)

    def test_warns_about_local_applications(self):
        self.oauth_client.redirect_uris = ["http://localhost/callback"]
        db.session.commit()
        self.sign_in()
        response = self.client.get(self.authorize_path(redirect_uri="http://localhost:51234/callback"))
        self.assertIn("application on this computer", response.text)
        self.assertIn("localhost:51234", response.text)

    def test_allow(self):
        self.sign_in()
        params = self.redirect_params(self.submit())

        self.assertEqual(params["state"], "some-state")
        self.assertEqual(params["iss"], self.issuer)
        code = OAuthAuthorizationCode.query.one()
        self.assertEqual(code.code_hash, hash_secret(params["code"]))
        self.assertEqual(code.grant.user, self.factory.user)
        self.assertEqual(code.grant.scopes, ["read", "execute"])
        self.assertEqual(code.grant.resource, f"{self.issuer}/api")

    def test_deny(self):
        self.sign_in()
        params = self.redirect_params(self.submit(decision="deny"))

        self.assertEqual(params["error"], "access_denied")
        self.assertEqual(params["iss"], self.issuer)
        self.assertEqual(OAuthGrant.query.count(), 0)

    def test_approval_requires_csrf_token(self):
        self.sign_in()
        for data in ({"decision": "allow"}, {"decision": "allow", "csrf_token": "wrong"}):
            self.assertEqual(self.client.post(self.authorize_path(), data=data).status_code, 400)
        self.assertEqual(OAuthGrant.query.count(), 0)

    def test_api_key_is_not_enough(self):
        api_key = self.factory.user.api_key
        db.session.commit()
        response = self.client.get(self.authorize_path(), headers={"Authorization": f"Key {api_key}"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get(self.authorize_path(api_key=api_key)).status_code, 403)
        # Not even along with a session, as the API key might be of another user.
        self.sign_in(self.factory.create_user())
        self.assertEqual(self.client.get(self.authorize_path(api_key=api_key)).status_code, 403)

    def test_disabled_user(self):
        self.sign_in()
        self.factory.user.disable()
        db.session.commit()
        self.assertIn("/login", self.client.get(self.authorize_path()).location)

    def test_never_redirects_to_unregistered_uri(self):
        self.sign_in()
        for overrides in (
            {"client_id": "unknown"},
            {"client_id": None},
            {"redirect_uri": "https://evil.example.com/"},
            {"redirect_uri": 'https://evil.example.com/"é'},
            {"redirect_uri": None},
            {"redirect_uri": "https://evil.example.com/", "response_type": "token"},
            {"redirect_uri": [REDIRECT_URI, "https://evil.example.com/"]},
        ):
            response = self.client.get(self.authorize_path(**overrides))
            self.assertEqual(response.status_code, 400, overrides)
            self.assertIsNone(response.location)

    def test_client_of_other_org(self):
        self.oauth_client.org = self.factory.create_org()
        db.session.commit()
        self.sign_in()
        self.assertEqual(self.client.get(self.authorize_path()).status_code, 400)

    def test_disabled_client(self):
        self.oauth_client.disabled_at = utcnow()
        db.session.commit()
        self.sign_in()
        self.assertEqual(self.client.get(self.authorize_path()).status_code, 400)

    def test_errors_sent_to_client(self):
        self.sign_in()
        for overrides, error in (
            ({"code_challenge": None}, "invalid_request"),
            ({"code_challenge_method": None}, "invalid_request"),
            ({"code_challenge_method": "plain"}, "invalid_request"),
            ({"scope": "read admin"}, "invalid_scope"),
            ({"resource": "https://other.example.com/"}, "invalid_target"),
            ({"response_type": "token"}, "unsupported_response_type"),
        ):
            params = self.redirect_params(self.client.get(self.authorize_path(**overrides)))
            self.assertEqual(params["error"], error, overrides)
            self.assertEqual(params["iss"], self.issuer)
            self.assertEqual(params["state"], "some-state")

    def test_invalid_parameters_with_special_characters(self):
        self.sign_in()
        self.assertEqual(self.client.get(self.authorize_path(response_type='"é')).status_code, 400)

    def test_scopes_are_limited_to_the_clients(self):
        self.oauth_client.scopes = ["read"]
        db.session.commit()
        self.get_code(scope="read write")
        self.assertEqual(OAuthGrant.query.one().scopes, ["read"])

        params = self.redirect_params(self.client.get(self.authorize_path(scope="write")))
        self.assertEqual(params["error"], "invalid_scope")

    def test_default_scope(self):
        self.get_code(scope=None)
        self.assertEqual(OAuthGrant.query.one().scopes, ["read"])


class TestToken(OAuthServerTestCase):
    def test_redeem_code(self):
        response = self.redeem(self.get_code())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.json["token_type"], "Bearer")
        self.assertEqual(response.json["expires_in"], 3600)
        self.assertEqual(response.json["scope"], "read execute")
        token = OAuthToken.query.one()
        self.assertEqual(token.access_token_hash, hash_secret(response.json["access_token"]))
        self.assertTrue(token.is_access_token_valid)

    def test_works_when_csrf_is_enforced(self):
        code = self.get_code()
        with patch.object(settings, "ENFORCE_CSRF", True):
            from redash.app import create_app

            app = create_app()
        self.assertEqual(self.redeem(code, client=app.test_client()).status_code, 200)

    def test_works_behind_proxy_that_ends_tls(self):
        # Test requests are plain HTTP to begin with, so this is about the address.
        code = self.get_code()
        self.assertEqual(self.redeem(code, headers={"Host": "10.0.0.1:5000"}).status_code, 200)

    def test_wrong_parameters(self):
        code = self.get_code()
        self.assertOAuthError(self.redeem(code, code_verifier="w" * 64), "invalid_grant")
        self.assertOAuthError(self.redeem(code, code_verifier=None), "invalid_request")
        self.assertOAuthError(self.redeem(code, redirect_uri="https://client.example.com/other"), "invalid_grant")
        self.assertOAuthError(self.redeem(code, client_id="unknown"), "invalid_client")
        self.assertOAuthError(self.redeem(code, resource="https://other.example.com"), "invalid_target")
        self.assertOAuthError(self.redeem("wrong"), "invalid_grant")
        self.assertOAuthError(self.request_token(grant_type='"é'), "unsupported_grant_type")
        self.assertEqual(OAuthToken.query.count(), 0)

    def test_code_of_other_client(self):
        code = self.get_code()
        self.create_client(client_id="other")
        self.assertOAuthError(self.redeem(code, client_id="other"), "invalid_grant")
        self.assertEqual(self.redeem(code).status_code, 200)

    def test_expired_code(self):
        code = self.get_code()
        OAuthAuthorizationCode.query.one().expires_at = utcnow() - timedelta(seconds=1)
        db.session.commit()
        self.assertOAuthError(self.redeem(code), "invalid_grant")

    def test_using_code_again_revokes_its_tokens(self):
        code = self.get_code()
        tokens = self.redeem(code).json

        self.assertOAuthError(self.redeem(code), "invalid_grant")

        self.assertFalse(OAuthToken.get_by_access_token(tokens["access_token"]).is_access_token_valid)
        self.assertOAuthError(self.refresh(tokens["refresh_token"]), "invalid_grant")

    def test_disabled_user(self):
        code = self.get_code()
        self.factory.user.disable()
        db.session.commit()
        self.assertOAuthError(self.redeem(code), "invalid_grant")

    def test_loopback_client(self):
        self.oauth_client.redirect_uris = ["http://localhost/callback"]
        db.session.commit()
        redirect_uri = "http://localhost:51234/callback"
        code = self.get_code(redirect_uri=redirect_uri)
        self.assertEqual(self.redeem(code, redirect_uri=redirect_uri).status_code, 200)

    def test_confidential_client(self):
        self.oauth_client.client_secret_hash = hash_secret("secret")
        db.session.commit()
        code = self.get_code()

        self.assertOAuthError(self.redeem(code), "invalid_client", 401)
        self.assertOAuthError(self.redeem(code, client_secret="wrong"), "invalid_client", 401)
        credentials = base64.b64encode(b"client-id:secret").decode()
        response = self.redeem(code, client_id=None, headers={"Authorization": f"Basic {credentials}"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.refresh(response.json["refresh_token"], client_secret="secret").status_code, 200)

    def test_public_client_with_secret(self):
        self.assertOAuthError(self.redeem(self.get_code(), client_secret="any"), "invalid_client", 401)

    def test_only_one_concurrent_request_gets_tokens(self):
        code = self.get_code()
        statuses = []
        barrier = threading.Barrier(5)

        def redeem():
            client = self.app.test_client()
            barrier.wait()
            statuses.append(self.redeem(code, client=client).status_code)

        # The factory's org is loaded lazily, which threads can't share.
        self.factory.org
        threads = [threading.Thread(target=redeem) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(sorted(statuses), [200, 400, 400, 400, 400])
        self.assertEqual(OAuthToken.query.count(), 1)


class TestRefresh(OAuthServerTestCase):
    def test_refresh(self):
        tokens = self.get_tokens()
        response = self.refresh(tokens["refresh_token"])

        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.json["refresh_token"], tokens["refresh_token"])
        self.assertEqual(response.json["scope"], "read execute")
        self.assertEqual(self.refresh(response.json["refresh_token"]).status_code, 200)

    def test_using_refresh_token_again_revokes_grant(self):
        old = self.get_tokens()["refresh_token"]
        new = self.refresh(old).json

        self.assertOAuthError(self.refresh(old), "invalid_grant")

        self.assertOAuthError(self.refresh(new["refresh_token"]), "invalid_grant")
        self.assertFalse(OAuthToken.get_by_access_token(new["access_token"]).is_access_token_valid)

    def test_other_client(self):
        refresh_token = self.get_tokens()["refresh_token"]
        self.refresh(refresh_token)
        self.create_client(client_id="other")

        self.assertOAuthError(self.refresh(refresh_token, client_id="other"), "invalid_grant")
        # Another client can't revoke the grant either.
        self.assertIsNone(OAuthGrant.query.one().revoked_at)

    def test_narrower_scope(self):
        tokens = self.get_tokens()
        narrow = self.refresh(tokens["refresh_token"], scope="read").json
        self.assertEqual(narrow["scope"], "read")
        self.assertEqual(OAuthToken.get_by_access_token(narrow["access_token"]).scopes, ["read"])
        # The refresh token keeps the original scopes.
        self.assertEqual(self.refresh(narrow["refresh_token"]).json["scope"], "read execute")

    def test_wider_scope(self):
        tokens = self.get_tokens()
        self.assertOAuthError(self.refresh(tokens["refresh_token"], scope="read write"), "invalid_scope")

    def test_inactive_grants(self):
        refresh_token = self.get_tokens()["refresh_token"]
        self.factory.user.disable()
        db.session.commit()
        self.assertOAuthError(self.refresh(refresh_token), "invalid_grant")
        self.factory.user.enable()
        OAuthToken.query.one().refresh_expires_at = utcnow() - timedelta(seconds=1)
        db.session.commit()
        self.assertOAuthError(self.refresh(refresh_token), "invalid_grant")

    def test_access_token_is_not_a_refresh_token(self):
        self.assertOAuthError(self.refresh(self.get_tokens()["access_token"]), "invalid_grant")


class TestRevoke(OAuthServerTestCase):
    def revoke(self, token, **params):
        return self.client.post(self.path("/oauth/revoke"), data={"client_id": "client-id", "token": token, **params})

    def test_refresh_token(self):
        tokens = self.get_tokens()
        self.assertEqual(self.revoke(tokens["refresh_token"]).status_code, 200)
        self.assertFalse(OAuthToken.get_by_access_token(tokens["access_token"]).is_access_token_valid)
        self.assertOAuthError(self.refresh(tokens["refresh_token"]), "invalid_grant")

    def test_access_token(self):
        tokens = self.get_tokens()
        # The hint is wrong on purpose: it's only a hint.
        self.assertEqual(self.revoke(tokens["access_token"], token_type_hint="refresh_token").status_code, 200)
        self.assertFalse(OAuthToken.get_by_access_token(tokens["access_token"]).is_access_token_valid)
        self.assertEqual(self.refresh(tokens["refresh_token"]).status_code, 200)

    def test_unknown_token(self):
        self.assertEqual(self.revoke("unknown").status_code, 200)

    def test_token_of_other_client(self):
        tokens = self.get_tokens()
        self.create_client(client_id="other")
        self.revoke(tokens["refresh_token"], client_id="other")
        self.assertTrue(OAuthToken.get_by_access_token(tokens["access_token"]).is_access_token_valid)


class TestCleanup(OAuthServerTestCase):
    def test_deletes_only_what_expired(self):
        expired = self.get_tokens()
        long_ago = utcnow() - timedelta(days=60)
        token = OAuthToken.get_by_access_token(expired["access_token"])
        token.access_expires_at = token.refresh_expires_at = long_ago
        OAuthAuthorizationCode.query.one().expires_at = long_ago
        db.session.commit()
        kept = self.get_tokens()

        delete_expired_oauth_data()

        self.assertEqual(OAuthToken.query.one().access_token_hash, hash_secret(kept["access_token"]))
        self.assertEqual(OAuthGrant.query.count(), 1)
        self.assertEqual(OAuthAuthorizationCode.query.count(), 1)


class TestCommands(OAuthServerTestCase):
    def run_command(self, *args):
        return CliRunner().invoke(manager, ["oauth_clients", *args])

    def test_create_public(self):
        result = self.run_command("create", "CLI Client", "--redirect-uri", "http://localhost/callback")
        self.assertEqual(result.exit_code, 0, result.output)
        client = OAuthClient.query.filter(OAuthClient.name == "CLI Client").one()
        self.assertIn(client.client_id, result.output)
        self.assertNotIn("secret", result.output)
        self.assertFalse(client.is_confidential)
        self.assertEqual(client.scopes, ["read", "execute", "write"])

    def test_create_confidential(self):
        result = self.run_command(
            "create", "Web Client", "--redirect-uri", REDIRECT_URI, "--scope", "read", "--confidential"
        )
        self.assertEqual(result.exit_code, 0, result.output)
        client = OAuthClient.query.filter(OAuthClient.name == "Web Client").one()
        secret = result.output.split("Client secret: ")[1].split("\n")[0]
        self.assertTrue(client.check_client_secret(secret))
        self.assertEqual(client.scopes, ["read"])

    def test_create_invalid(self):
        self.assertNotEqual(self.run_command("create", "Bad", "--redirect-uri", "http://example.com").exit_code, 0)
        self.assertNotEqual(
            self.run_command("create", "Bad", "--redirect-uri", REDIRECT_URI, "--org", "nope").exit_code, 0
        )

    def test_disable_and_enable(self):
        tokens = self.get_tokens()
        self.assertEqual(self.run_command("disable", "client-id").exit_code, 0)
        db.session.expire_all()
        self.assertFalse(OAuthToken.get_by_access_token(tokens["access_token"]).is_access_token_valid)
        self.assertOAuthError(self.refresh(tokens["refresh_token"]), "invalid_client")
        self.assertIn("Enabled: False", self.run_command("list").output)
        self.assertEqual(self.run_command("enable", "client-id").exit_code, 0)
        self.assertEqual(self.refresh(tokens["refresh_token"]).status_code, 200)

    def test_delete(self):
        self.get_tokens()
        self.assertEqual(self.run_command("delete", "client-id").exit_code, 0)
        self.assertEqual(OAuthClient.query.count(), 0)
        self.assertEqual(OAuthToken.query.count(), 0)
        self.assertNotEqual(self.run_command("delete", "client-id").exit_code, 0)


class TestMigration(BaseTestCase):
    tables = ["oauth_clients", "oauth_grants", "oauth_authorization_codes", "oauth_tokens"]

    def describe(self):
        inspector = inspect(db.engine)
        return {
            table: {
                "columns": {c["name"]: (str(c["type"]), c["nullable"]) for c in inspector.get_columns(table)},
                "indexes": {i["name"]: (i["column_names"], i["unique"]) for i in inspector.get_indexes(table)},
                "foreign_keys": {
                    tuple(k["constrained_columns"]): (k["referred_table"], k["options"])
                    for k in inspector.get_foreign_keys(table)
                },
            }
            for table in self.tables
        }

    def test_creates_the_same_tables_as_the_models(self):
        db.session.commit()
        expected = self.describe()

        run_migration("3c1f0e6b7a52", "downgrade")
        self.assertFalse(set(self.tables) & set(inspect(db.engine).get_table_names()))
        run_migration("3c1f0e6b7a52")

        self.assertEqual(self.describe(), expected)
