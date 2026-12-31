from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from redash.authentication import saml_auth
from tests import BaseTestCase

SSO_URL = "https://idp.example.com/sso"


class SubjectStub:
    text = "saml@example.com"


class ResponseStub:
    ava = {"FirstName": ["Some"], "LastName": ["User"]}

    def get_identity(self):
        pass

    def get_subject(self):
        return SubjectStub()


class TestNextPath(BaseTestCase):
    def setUp(self):
        super().setUp()
        for name, value in {
            "auth_saml_enabled": True,
            "auth_saml_type": "static",
            "auth_saml_entity_id": "redash",
            "auth_saml_sso_url": SSO_URL,
            "auth_saml_x509_cert": "MIIB",
        }.items():
            self.factory.org.set_setting(name, value)
        self.index = f"/{self.factory.org.slug}/"

    def start(self, **params):
        response = self.client.get("/default/saml/login", query_string=params)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.startswith(SSO_URL), response.location)
        return parse_qs(urlsplit(response.location).query).get("RelayState", [None])[0]

    def finish(self, relay_state=None):
        data = {"SAMLResponse": "response"}
        if relay_state is not None:
            data["RelayState"] = relay_state
        with patch.object(saml_auth.Saml2Client, "parse_authn_request_response", return_value=ResponseStub()):
            response = self.app.test_client().post("/default/saml/callback", data=data)
        self.assertEqual(response.status_code, 302)
        return response.location

    def test_returns_to_next_path(self):
        path = "/default/oauth/authorize?client_id=a&scope=read%20execute&state=" + "s" * 200
        relay_state = self.start(next=path)
        self.assertLessEqual(len(relay_state), 80)
        self.assertEqual(self.finish(relay_state), path)
        # Only works once.
        self.assertEqual(self.finish(relay_state), self.index)

    def test_without_next_path(self):
        self.assertIsNone(self.start())
        self.assertEqual(self.finish(), self.index)

    def test_ignores_unusable_next_path(self):
        for path in ("http://[", "/" + "a" * 5000):
            self.assertIsNone(self.start(next=path))

    def test_never_leaves_the_site(self):
        self.assertEqual(self.finish(self.start(next="https://evil.example.com/path")), "/path")
        self.assertEqual(self.finish("https://evil.example.com/path"), self.index)
        self.assertEqual(self.finish("/queries"), self.index)
