import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import TestCase
from unittest.mock import patch

from requests import ConnectionError

from redash import redis_connection
from redash.authentication import oauth_client_metadata
from redash.authentication.oauth_client_metadata import (
    MAX_DOCUMENT_SIZE,
    ClientMetadataError,
    InvalidDocument,
    get_client_metadata,
    is_client_metadata_url,
    parse_client_metadata,
)
from redash.authentication.oauth_server import get_client_from_metadata, save_client
from redash.models import db
from redash.models.oauth import OAuthClient, OAuthGrant
from redash.utils import utcnow
from redash.utils.requests_session import UnacceptableAddressException
from tests.test_oauth_server import OAuthServerTestCase

URL = "https://app.example.com/oauth/client.json"
REDIRECT_URI = "https://app.example.com/callback"


def make_document(**kwargs):
    document = {"client_id": URL, "client_name": "Some App", "redirect_uris": [REDIRECT_URI], **kwargs}
    return json.dumps({k: v for k, v in document.items() if v is not None}).encode()


class TestURL(TestCase):
    def test_valid(self):
        for url in (URL, "https://app.example.com/", "https://app.example.com:8443/client.json?v=1"):
            self.assertTrue(is_client_metadata_url(url), url)

    def test_invalid(self):
        for url in (
            "client-id",
            "http://app.example.com/client.json",
            "https://app.example.com",
            "https:///client.json",
            "https://user@app.example.com/client.json",
            "https://app.example.com:port/client.json",
            "https://app.example.com/client.json#fragment",
            "https://app.example.com/../client.json",
            "https://app.example.com/a/%2E%2e/client.json",
            "https://app.example.com/./client.json",
            "https://app.example.com/client .json",
            "https://app.example.com\\@evil.example.com/",
            "https://app.example.com/client.json\n",
            "https://аpp.example.com/client.json",
            "https://app.example.com/" + "a" * 2000,
        ):
            self.assertFalse(is_client_metadata_url(url), url)


class TestDocument(TestCase):
    def test_valid(self):
        expected = {"name": "Some App", "redirect_uris": [REDIRECT_URI]}
        for document in (
            make_document(),
            make_document(token_endpoint_auth_method="none"),
            # What ChatGPT's looks like.
            make_document(
                token_endpoint_auth_method="private_key_jwt",
                token_endpoint_auth_methods_supported=["none", "private_key_jwt"],
            ),
            make_document(redirect_uris=[REDIRECT_URI, "app://callback", "http://app.example.com/callback", 1]),
        ):
            self.assertEqual(parse_client_metadata(URL, document), expected)

    def test_invalid(self):
        for document in (
            b"",
            b"<html>",
            b"\xff",
            b"[]",
            b"[" * 9000,
            make_document(client_id=None),
            make_document(client_id="https://other.example.com/client.json"),
            make_document(client_secret="secret"),
            make_document(token_endpoint_auth_method="client_secret_basic"),
            make_document(token_endpoint_auth_method="private_key_jwt"),
            make_document(redirect_uris=None),
            make_document(redirect_uris=REDIRECT_URI),
            make_document(redirect_uris=[]),
            make_document(redirect_uris=["app://callback"]),
        ):
            with self.assertRaises(InvalidDocument, msg=document[:100]):
                parse_client_metadata(URL, document)

    def test_name(self):
        for name, expected in (
            (None, "app.example.com"),
            (5, "app.example.com"),
            (" \u200b ", "app.example.com"),
            ("Some\u202e\n  App", "Some App"),
            ("a" * 500, "a" * 100),
        ):
            self.assertEqual(parse_client_metadata(URL, make_document(client_name=name))["name"], expected)


class TestFetch(TestCase):
    """Loads documents from an actual server."""

    def setUp(self):
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                test.paths.append(self.path)
                test.respond(self)

            def log_message(self, *args):
                pass

        self.paths = []
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/client.json"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def respond(self, handler, status=200, content=b"{}", **headers):
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(content)

    def fetch(self):
        with patch("redash.utils.ssrf.is_ip_allowed", return_value=True), patch(
            "redash.utils.ssrf.ALLOWED_PORTS", {self.server.server_port}
        ):
            return oauth_client_metadata._fetch(self.url)

    def test_success(self):
        self.assertEqual(self.fetch(), b"{}")

    def test_private_addresses_are_blocked(self):
        # Allows the port, so that it's the address that's blocked.
        with patch("redash.utils.ssrf.ALLOWED_PORTS", {self.server.server_port}):
            with self.assertRaises(UnacceptableAddressException):
                oauth_client_metadata._fetch(self.url)
        self.assertEqual(self.paths, [])

    def test_redirects_arent_followed(self):
        self.respond = lambda handler: TestFetch.respond(self, handler, 302, Location="/other.json")
        with self.assertRaises(InvalidDocument):
            self.fetch()
        self.assertEqual(self.paths, ["/client.json"])

    def test_errors_and_large_documents(self):
        for status, content in ((404, b"{}"), (200, b" " * (MAX_DOCUMENT_SIZE + 1))):
            self.respond = lambda handler: TestFetch.respond(self, handler, status, content)
            with self.assertRaises(InvalidDocument):
                self.fetch()

    def test_slow_responses(self):
        def respond(handler):
            handler.send_response(200)
            handler.end_headers()
            try:
                while not stop.wait(0.05):
                    handler.wfile.write(b" ")
                    handler.wfile.flush()
            except OSError:
                pass

        stop = threading.Event()
        self.addCleanup(stop.set)
        self.respond = respond
        with patch.object(oauth_client_metadata, "TIMEOUT", 0.3), self.assertRaises(InvalidDocument):
            self.fetch()


class TestCache(OAuthServerTestCase):
    def test_only_valid_documents_are_cached(self):
        with patch.object(oauth_client_metadata, "_fetch") as fetch:
            for failure in (ConnectionError(), UnacceptableAddressException(), InvalidDocument()):
                fetch.side_effect = failure
                with self.assertRaises(ClientMetadataError):
                    get_client_metadata(URL)
            fetch.side_effect = None
            fetch.return_value = make_document()
            self.assertEqual(get_client_metadata(URL), get_client_metadata(URL))
            self.assertEqual(fetch.call_count, 4)
        self.assertGreater(redis_connection.ttl(f"oauth_client_metadata:{URL}"), 0)


class TestFlow(OAuthServerTestCase):
    params = {"client_id": URL, "redirect_uri": REDIRECT_URI}

    def setUp(self):
        super().setUp()
        patcher = patch.object(oauth_client_metadata, "_fetch", return_value=make_document())
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)

    def find_client(self):
        return OAuthClient.query.filter(OAuthClient.client_id == URL).one_or_none()

    def test_connecting(self):
        code = self.get_code(**self.params)
        response = self.redeem(code, **self.params)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.refresh(response.json["refresh_token"], client_id=URL).status_code, 200)
        self.assertEqual(self.fetch.call_count, 1)

        client = self.find_client()
        self.assertEqual((client.name, client.redirect_uris), ("Some App", [REDIRECT_URI]))
        self.assertFalse(client.is_confidential)

        # Approving again uses the same client.
        self.get_code(**self.params)
        self.assertEqual({grant.client_id for grant in OAuthGrant.query}, {client.id})

    def test_consent_page_says_where_it_comes_from(self):
        self.sign_in()
        self.assertIn("app.example.com</strong>", self.client.get(self.authorize_path(**self.params)).text)
        self.assertNotIn("registered by an administrator", self.client.get(self.authorize_path()).text)

    def test_only_saved_once_approved(self):
        self.sign_in()
        self.assertEqual(self.client.get(self.authorize_path(**self.params)).status_code, 200)
        self.assertEqual(
            self.redirect_params(self.submit("deny", **self.params), REDIRECT_URI)["error"], "access_denied"
        )
        self.assertIsNone(self.find_client())

    def test_details_are_updated(self):
        self.get_code(**self.params)
        redis_connection.flushdb()
        self.fetch.return_value = make_document(client_name="New Name", redirect_uris=["https://new.example.com/"])
        self.assertEqual(self.client.get(self.authorize_path(**self.params)).status_code, 400)
        self.get_code(client_id=URL, redirect_uri="https://new.example.com/")
        db.session.expire_all()
        self.assertEqual(self.find_client().name, "New Name")

    def test_other_redirect_uris_are_rejected(self):
        self.sign_in()
        response = self.client.get(self.authorize_path(client_id=URL, redirect_uri="https://evil.example.com/"))
        self.assertEqual(response.status_code, 400)

    def test_failure_doesnt_redirect(self):
        self.sign_in()
        self.fetch.side_effect = ConnectionError()
        response = self.client.get(self.authorize_path(**self.params))
        self.assertEqual(response.status_code, 400)
        self.assertIn("load valid details about this application", response.text)

    def test_disabled_clients_stay_disabled(self):
        self.get_code(**self.params)
        self.find_client().disabled_at = utcnow()
        db.session.commit()
        self.fetch.reset_mock()
        redis_connection.flushdb()
        self.assertEqual(self.client.get(self.authorize_path(**self.params)).status_code, 400)
        self.fetch.assert_not_called()
        self.assertIsNotNone(self.find_client().disabled_at)

    def test_nothing_is_loaded_without_signing_in(self):
        self.assertEqual(self.client.get(self.authorize_path(**self.params)).status_code, 302)
        self.assertEqual(self.redeem("code", **self.params).status_code, 400)
        self.client.post(self.path("/oauth/revoke"), data={"client_id": URL, "token": "token"})
        self.fetch.assert_not_called()

    def test_approved_by_someone_else_at_the_same_time(self):
        client = get_client_from_metadata(URL, self.factory.org)
        other = self.create_client(client_id=URL)
        self.assertEqual(save_client(client).id, other.id)
