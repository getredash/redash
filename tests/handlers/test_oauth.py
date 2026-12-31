from redash.models import db
from redash.models.oauth import OAuthClient
from redash.utils import utcnow
from tests.test_oauth_resource import OAuthResourceTestCase


class TestConnections(OAuthResourceTestCase):
    def list(self, user=None):
        return self.make_request("get", "/api/oauth/connections", user=user).json

    def test_list(self):
        self.create_token("read")
        self.create_token("write")
        self.create_token(client=self.create_client(client_id="https://app.example.com/client.json", name="App"))
        self.create_token("execute", user=self.factory.create_user())

        app, client = self.list()
        self.assertEqual((app["name"], app["is_self_described"]), ("App", True))
        self.assertEqual((client["name"], client["is_self_described"]), ("Test Client", False))
        self.assertEqual(client["scopes"], ["read", "write"])

    def test_only_lists_working_connections(self):
        now = utcnow()
        self.create_token(access_expires_at=now, refresh_expires_at=now)
        self.create_token(access_expires_at=now, refresh_used_at=now)
        self.assertEqual(self.list(), [])
        # Can still be refreshed:
        self.create_token(access_expires_at=now)
        self.assertEqual(len(self.list()), 1)

    def test_revoke(self):
        other_user = self.factory.create_user()
        tokens = [self.create_token(), self.create_token("write")]
        other_token = self.create_token(user=other_user)

        response = self.make_request("delete", f"/api/oauth/connections/{self.oauth_client.id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.list(), [])
        for token in tokens:
            self.assertInvalidToken(self.api("GET", "/api/queries", token))
        self.assertEqual(self.api("GET", "/api/queries", other_token).status_code, 200)

    def test_revoke_disabled(self):
        client = self.create_client(client_id="off", name="Zzz", disabled_at=utcnow())
        token = self.create_token(client=client)
        self.assertEqual([c["is_disabled"] for c in self.list()], [True])
        (listed,) = self.make_request("get", "/api/oauth/clients", user=self.factory.create_admin()).json[1:]
        self.assertEqual((listed["client_id"], listed["users_count"]), ("off", 0))

        self.make_request("delete", f"/api/oauth/connections/{client.id}")
        self.assertEqual(self.list(), [])
        client.disabled_at = None
        db.session.commit()
        self.assertInvalidToken(self.api("GET", "/api/queries", token))

    def test_revoke_in_other_organization(self):
        client = self.create_client(org=self.factory.create_org(), client_id="other")
        self.assertEqual(self.make_request("delete", f"/api/oauth/connections/{client.id}").status_code, 404)


class TestClients(OAuthResourceTestCase):
    def test_requires_admin(self):
        path = f"/api/oauth/clients/{self.oauth_client.id}/disable"
        for method, path in (("get", "/api/oauth/clients"), ("post", path), ("delete", path)):
            self.assertEqual(self.make_request(method, path).status_code, 403)

    def test_list(self):
        self.create_client(org=self.factory.create_org(), client_id="other")
        for user in (self.factory.user, self.factory.user, self.factory.create_user()):
            self.create_token(user=user)
        self.create_token(user=self.factory.create_user(disabled_at=utcnow()))
        self.create_token(user=self.factory.create_user(), access_expires_at=utcnow(), refresh_expires_at=utcnow())

        (client,) = self.make_request("get", "/api/oauth/clients", user=self.factory.create_admin()).json
        self.assertEqual((client["name"], client["users_count"], client["is_disabled"]), ("Test Client", 2, False))
        self.assertNotIn("client_secret_hash", client)

    def test_disable_and_enable(self):
        admin = self.factory.create_admin()
        token = self.create_token()
        path = f"/api/oauth/clients/{self.oauth_client.id}/disable"

        self.assertTrue(self.make_request("post", path, user=admin).json["is_disabled"])
        self.assertInvalidToken(self.api("GET", "/api/queries", token))
        self.assertFalse(self.make_request("delete", path, user=admin).json["is_disabled"])
        self.assertEqual(self.api("GET", "/api/queries", token).status_code, 200)

    def test_other_organization(self):
        client = self.create_client(org=self.factory.create_org(), client_id="other")
        path = f"/api/oauth/clients/{client.id}/disable"
        self.assertEqual(self.make_request("post", path, user=self.factory.create_admin()).status_code, 404)
        self.assertIsNone(db.session.get(OAuthClient, client.id).disabled_at)
