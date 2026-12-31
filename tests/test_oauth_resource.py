from datetime import timedelta
from unittest.mock import patch

from redash import settings
from redash.authentication.oauth_resource import ENDPOINT_SCOPES, get_api_resource
from redash.models import ApiKey, Query, db
from redash.models.oauth import OAuthGrant, OAuthToken, hash_secret
from redash.settings.organization import settings as org_settings
from redash.utils import utcnow
from tests.test_oauth_server import HOST, OAuthServerTestCase

# API endpoints that OAuth tokens can't be used with, for these reasons:
UNAVAILABLE = {
    # Administration, and other users' details.
    "data_source": {"GET", "POST", "DELETE"},
    "data_source_types": {"GET"},
    "data_sources": {"POST"},
    "datasourcepauseresource": {"POST", "DELETE"},
    "datasourcetestresource": {"POST"},
    "destination": {"GET", "POST", "DELETE"},
    "destination_types": {"GET"},
    "destinations": {"GET", "POST"},
    "events": {"GET", "POST"},
    "group": {"GET", "POST", "DELETE"},
    "group_data_source": {"POST", "DELETE"},
    "group_data_sources": {"GET", "POST"},
    "group_member": {"DELETE"},
    "group_members": {"GET", "POST"},
    "groups": {"GET", "POST"},
    "organization_settings": {"GET", "POST"},
    "redash.organization_status": {"GET"},
    "redash.outdated_queries": {"GET"},
    "redash.queries_rq_status": {"GET"},
    "user": {"GET", "POST", "DELETE"},
    "user_disable": {"POST", "DELETE"},
    "user_invite": {"POST"},
    "user_reset_password": {"POST"},
    "users": {"GET", "POST"},
    # API keys and sharing: these give access that isn't limited by the token's scopes.
    "check_permissions": {"GET"},
    "dashboard_share": {"POST", "DELETE"},
    "object_permissions": {"GET", "POST", "DELETE"},
    "public_dashboard": {"GET"},
    "query_regenerate_api_key": {"POST"},
    "user_regenerate_api_key": {"POST"},
    "oauth_client_disable": {"POST", "DELETE"},
    "oauth_clients": {"GET"},
    "oauth_connection": {"DELETE"},
    "oauth_connections": {"GET"},
    # Not covered by what the scopes say to users.
    "query_snippet": {"POST", "DELETE"},
    "query_snippets": {"POST"},
    # For Redash's own frontend.
    "redash.config": {"GET"},
    "redash.session": {"GET"},
}


class OAuthResourceTestCase(OAuthServerTestCase):
    def create_token(self, scopes="read", user=None, client=None, **kwargs):
        user = user or self.factory.user
        grant = OAuthGrant(
            client=client or self.oauth_client,
            user=user,
            scopes=scopes.split(),
            resource=kwargs.pop("resource", f"{self.issuer}/api"),
        )
        value = f"redash_oat_{OAuthToken.query.count()}"
        args = {
            "grant": grant,
            "scopes": scopes.split(),
            "access_token_hash": hash_secret(value),
            "access_expires_at": utcnow() + timedelta(hours=1),
            "refresh_token_hash": hash_secret("refresh" + value),
            "refresh_expires_at": utcnow() + timedelta(days=1),
        }
        args.update(kwargs)
        db.session.add(OAuthToken(**args))
        db.session.commit()
        return value

    def api(self, method, path, token, client=None, scheme="Bearer", **kwargs):
        return (client or self.app.test_client()).open(
            self.path(path), method=method, headers={"Authorization": f"{scheme} {token}"}, **kwargs
        )

    def assertInvalidToken(self, response):
        self.assertEqual(response.status_code, 401, response.text)
        challenge = response.headers["WWW-Authenticate"]
        self.assertTrue(challenge.startswith('Bearer error="invalid_token"'), challenge)
        self.assertIn(self.metadata_url, challenge)

    def assertInsufficientScope(self, response, scope):
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(
            response.headers["WWW-Authenticate"],
            f'Bearer error="insufficient_scope", scope="{scope}", resource_metadata="{self.metadata_url}"',
        )

    @property
    def metadata_url(self):
        return f"{HOST}/.well-known/oauth-protected-resource/{self.factory.org.slug}/api"


class TestEndpointScopes(OAuthResourceTestCase):
    def test_every_api_endpoint_has_a_decision(self):
        """Fails for new endpoints. Add them to ENDPOINT_SCOPES, or to UNAVAILABLE above."""
        endpoints = {}
        for rule in self.app.url_map.iter_rules():
            if "/api/" in rule.rule and rule.endpoint != "oauth_server.resource_metadata":
                endpoints.setdefault(rule.endpoint, set()).update(rule.methods - {"HEAD", "OPTIONS"})

        decisions = {endpoint: set(methods) for endpoint, methods in ENDPOINT_SCOPES.items()}
        for endpoint, methods in UNAVAILABLE.items():
            self.assertFalse(decisions.get(endpoint, set()) & methods, endpoint)
            decisions.setdefault(endpoint, set()).update(methods)
        self.assertEqual(decisions, endpoints)

    def test_only_known_scopes(self):
        used = {scope for methods in ENDPOINT_SCOPES.values() for scopes in methods.values() for scope in scopes}
        self.assertEqual(used, set(settings.OAUTH_SERVER_SCOPES))


class TestAuthentication(OAuthResourceTestCase):
    def test_token_from_the_whole_flow(self):
        query = self.factory.create_query()
        token = self.get_tokens()["access_token"]
        response = self.api("GET", f"/api/queries/{query.id}", token)
        self.assertEqual((response.status_code, response.json["id"]), (200, query.id))

    def test_current_user(self):
        user = self.factory.user
        for scope in ("read", "execute", "write"):
            response = self.api("GET", "/api/users/me", self.create_token(scope))
            self.assertEqual(response.json, {"id": user.id, "name": user.name, "email": user.email})
        self.assertEqual(self.api("GET", f"/api/users/{user.id}", self.create_token()).status_code, 403)

    def test_scheme_is_case_insensitive(self):
        self.assertEqual(self.api("GET", "/api/queries", self.create_token(), scheme="bearer").status_code, 200)

    def test_doesnt_create_a_session(self):
        client = self.app.test_client()
        self.assertEqual(self.api("GET", "/api/queries", self.create_token(), client=client).status_code, 200)
        with client.session_transaction() as session:
            self.assertNotIn("_user_id", session)
        self.assertEqual(client.get(self.path("/api/queries")).status_code, 404)

    def test_invalid_tokens(self):
        other_org = self.factory.create_org()
        other_user = self.factory.create_user(org=other_org)
        other_client = self.create_client(org=other_org, client_id="other")
        for name, token in {
            "unknown": "redash_oat_unknown",
            "expired": self.create_token(access_expires_at=utcnow()),
            "other audience": self.create_token(resource=f"{self.issuer}/mcp"),
            "other organization": self.create_token(user=other_user, client=other_client),
            "other organization, same audience": self.create_token(
                user=other_user, client=other_client, resource=get_api_resource(self.factory.org)
            ),
            "disabled user": self.create_token(user=self.factory.create_user(disabled_at=utcnow())),
            "disabled client": self.create_token(client=self.create_client(client_id="off", disabled_at=utcnow())),
        }.items():
            with self.subTest(name):
                self.assertInvalidToken(self.api("GET", "/api/queries", token))

    def test_revoked_grant(self):
        token = self.create_token()
        OAuthGrant.query.one().revoke()
        db.session.commit()
        self.assertInvalidToken(self.api("GET", "/api/queries", token))

    def test_refresh_token_isnt_accepted(self):
        token = self.get_tokens()["refresh_token"]
        self.assertEqual(self.api("GET", "/api/queries", token).status_code, 404)

    def test_no_fallback_to_session_or_api_key(self):
        self.sign_in(self.factory.create_admin())
        api_key = self.factory.user.api_key
        for path in ("/api/queries", f"/api/queries?api_key={api_key}"):
            response = self.client.get(
                f"/{self.factory.org.slug}{path}", headers={"Authorization": "Bearer redash_oat_unknown"}
            )
            self.assertInvalidToken(response)

    def test_takes_precedence_over_session_and_api_key(self):
        admin = self.factory.create_admin()
        self.sign_in(admin)
        token = self.create_token()
        self.assertEqual(self.api("GET", "/api/users", token, client=self.client).status_code, 403)
        self.assertInsufficientScope(
            self.client.post(
                f"/{self.factory.org.slug}/api/queries?api_key={admin.api_key}",
                headers={"Authorization": f"Bearer {token}"},
                json={},
            ),
            "write",
        )

    def test_not_accepted_elsewhere(self):
        token = self.create_token()
        client = self.app.test_client()
        self.assertEqual(client.get(self.path("/api/queries", access_token=token)).status_code, 404)
        self.assertEqual(client.get(self.path("/api/queries", api_key=token)).status_code, 404)
        self.assertEqual(self.api("GET", "/api/queries", token, scheme="Key").status_code, 404)

    def test_works_with_enforced_form_tokens(self):
        with patch.object(settings, "ENFORCE_CSRF", True):
            from redash.app import create_app

            app = create_app()
        path = self.path("/api/queries/format")
        headers = {"Authorization": f"Bearer {self.create_token()}"}
        response = app.test_client().post(path, headers=headers, json={"query": "select 1"})
        self.assertEqual(response.status_code, 200, response.text)
        headers = {"Authorization": "Bearer redash_oat_unknown"}
        self.assertInvalidToken(app.test_client().post(path, headers=headers, json={"query": "select 1"}))

    def test_jwt_login_with_the_same_header(self):
        jwt_settings = {"auth_jwt_login_enabled": True, "auth_jwt_auth_header_name": "Authorization"}
        token = self.create_token()
        with (
            patch.dict(org_settings, jwt_settings),
            patch("redash.authentication.jwt_auth.get_public_keys", return_value=[]),
        ):
            self.assertEqual(self.api("GET", "/api/queries", token).status_code, 200)
            self.assertInvalidToken(self.api("GET", "/api/queries", "redash_oat_unknown"))
            # Clients that have a secret can send it in this header too.
            response = self.app.test_client().post(
                self.path("/oauth/token"),
                data={"grant_type": "refresh_token", "refresh_token": "a"},
                headers={"Authorization": "Basic YTpi"},
            )
            self.assertEqual((response.status_code, response.json["error"]), (401, "invalid_client"))

    def test_rejected_requests_are_measured(self):
        with patch("redash.metrics.request.statsd_client.timing") as timing:
            self.assertInvalidToken(self.api("GET", "/api/queries", "redash_oat_unknown"))
        self.assertEqual(timing.call_args.args[0], "requests.queries.get")

    def test_expired_token_doesnt_prevent_refreshing(self):
        tokens = self.get_tokens()
        OAuthToken.query.update({"access_expires_at": utcnow()})
        db.session.commit()
        response = self.refresh(tokens["refresh_token"], headers={"Authorization": f"Bearer {tokens['access_token']}"})
        self.assertEqual(response.status_code, 200, response.text)

    def test_cant_approve_clients(self):
        self.sign_in()
        token = self.create_token("read execute write")
        for value, status_code in ((token, 403), ("redash_oat_unknown", 401)):
            response = self.client.get(self.authorize_path(), headers={"Authorization": f"Bearer {value}"})
            self.assertEqual(response.status_code, status_code)

    def test_resource_metadata(self):
        response = self.client.get(self.metadata_url[len(HOST) :])
        self.assertEqual(
            response.json,
            {
                "resource": f"{self.issuer}/api",
                "authorization_servers": [self.issuer],
                "scopes_supported": ["read", "execute", "write"],
                "bearer_methods_supported": ["header"],
            },
        )

    def test_metadata_url_with_a_single_organization(self):
        from redash.authentication.oauth_resource import get_api_resource_metadata_url

        with patch.object(settings, "MULTI_ORG", False):
            self.assertEqual(
                get_api_resource_metadata_url(self.factory.org), f"{HOST}/.well-known/oauth-protected-resource/api"
            )


class TestScopes(OAuthResourceTestCase):
    def test_each_scope(self):
        query = self.factory.create_query()
        requests = {
            "read": ("GET", f"/api/queries/{query.id}", None),
            "write": ("POST", f"/api/queries/{query.id}", {"name": "New name"}),
            "execute": ("POST", f"/api/queries/{query.id}/results", {"max_age": -1}),
        }
        for token_scope in requests:
            token = self.create_token(token_scope)
            for scope, (method, path, data) in requests.items():
                with self.subTest(token=token_scope, request=scope):
                    response = self.api(method, path, token, json=data)
                    if scope == token_scope:
                        self.assertEqual(response.status_code, 200, response.text)
                    else:
                        self.assertInsufficientScope(response, scope)

    def test_head_requests_need_the_same_scope(self):
        self.assertEqual(self.api("HEAD", "/api/queries", self.create_token("read")).status_code, 200)
        self.assertEqual(self.api("HEAD", "/api/queries", self.create_token("execute")).status_code, 403)

    def test_unavailable_even_with_all_scopes_and_permissions(self):
        admin = self.factory.create_admin()
        token = self.create_token("read execute write", user=admin)
        for method, path in (
            ("GET", "/api/users"),
            ("GET", f"/api/users/{admin.id}"),
            ("POST", f"/api/users/{admin.id}"),
            ("POST", f"/api/users/{admin.id}/regenerate_api_key"),
            ("GET", "/api/settings/organization"),
            ("GET", "/api/admin/queries/outdated"),
            ("GET", "/api/session"),
            ("GET", "/api/unknown"),
            ("GET", "/"),
        ):
            with self.subTest(f"{method} {path}"):
                response = self.api(method, path, token)
                self.assertEqual(response.status_code, 403)
                # No other scope would help.
                self.assertNotIn("WWW-Authenticate", response.headers)

    def test_user_permissions_still_apply(self):
        data_source = self.factory.create_data_source(group=self.factory.create_group())
        query = self.factory.create_query(data_source=data_source)
        token = self.create_token("read execute write")
        for method, path in (
            ("GET", f"/api/queries/{query.id}"),
            ("POST", f"/api/queries/{query.id}/refresh"),
            ("GET", f"/api/data_sources/{data_source.id}/schema"),
        ):
            self.assertEqual(self.api(method, path, token).status_code, 403)
        someone_elses = self.factory.create_query(user=self.factory.create_user())
        self.assertEqual(self.api("DELETE", f"/api/queries/{someone_elses.id}", token).status_code, 403)


class TestSchedules(OAuthResourceTestCase):
    schedule = {"interval": 3600, "time": None, "day_of_week": None, "until": None}

    def create(self, scopes, **kwargs):
        data = {"name": "Q", "query": "select 1", "data_source_id": self.factory.data_source.id, "options": {}}
        return self.api("POST", "/api/queries", self.create_token(scopes), json={**data, **kwargs})

    def test_create(self):
        self.assertEqual(self.create("write", schedule=None).status_code, 200)
        self.assertInsufficientScope(self.create("write", schedule=self.schedule), "execute")
        self.assertEqual(Query.query.count(), 1)
        self.assertEqual(self.create("write execute", schedule=self.schedule).status_code, 200)

    def test_update(self):
        plain = self.factory.create_query()
        scheduled = self.factory.create_query(schedule=self.schedule)
        text = scheduled.query_text
        token = self.create_token("write")
        for query, data, allowed in (
            (plain, {"query": "select 2"}, True),
            (plain, {"schedule": self.schedule}, False),
            (scheduled, {"name": "New name", "query": text, "schedule": self.schedule}, True),
            (scheduled, {"query": "select 2"}, False),
            (scheduled, {"query_text": "select 2"}, False),
            (scheduled, {"options": {"parameters": [{"name": "a", "type": "text"}]}}, False),
            (scheduled, {"schedule": {**self.schedule, "interval": 60}}, False),
            (scheduled, {"query": "select 2", "schedule": None}, True),
        ):
            with self.subTest(data):
                response = self.api("POST", f"/api/queries/{query.id}", token, json=data)
                if allowed:
                    self.assertEqual(response.status_code, 200, response.text)
                else:
                    self.assertInsufficientScope(response, "execute")
        self.assertIsNone(db.session.get(Query, plain.id).schedule)

    def test_doesnt_affect_other_requests(self):
        query = self.factory.create_query()
        response = self.make_request("post", f"/api/queries/{query.id}", data={"schedule": self.schedule})
        self.assertEqual(response.status_code, 200)


class TestSecrets(OAuthResourceTestCase):
    def test_no_api_keys(self):
        query = self.factory.create_query()
        visualization = self.factory.create_visualization(query_rel=query)
        widget = self.factory.create_widget(visualization=visualization)
        alert = self.factory.create_alert(query_rel=query)
        dashboard_key = ApiKey.create_for_object(widget.dashboard, self.factory.user)
        db.session.commit()
        secrets = [query.api_key, dashboard_key.api_key, self.factory.user.api_key]
        token = self.create_token("read write")

        for method, path, data in (
            ("GET", "/api/queries", None),
            ("GET", "/api/queries/my", None),
            ("GET", "/api/queries/recent", None),
            ("GET", f"/api/queries/{query.id}", None),
            ("POST", f"/api/queries/{query.id}", {"name": "New name"}),
            ("GET", "/api/alerts", None),
            ("GET", f"/api/alerts/{alert.id}", None),
            ("GET", "/api/dashboards", None),
            ("GET", f"/api/dashboards/{widget.dashboard.id}", None),
            ("POST", f"/api/dashboards/{widget.dashboard.id}", {"name": "New name"}),
            ("POST", f"/api/visualizations/{visualization.id}", {"name": "New name"}),
        ):
            with self.subTest(f"{method} {path}"):
                response = self.api(method, path, token, json=data)
                self.assertEqual(response.status_code, 200, response.text)
                for secret in secrets:
                    self.assertNotIn(secret, response.text)

    def test_users_still_get_them(self):
        query = self.factory.create_query()
        self.assertEqual(self.make_request("get", f"/api/queries/{query.id}").json["api_key"], query.api_key)


class TestEvents(OAuthResourceTestCase):
    def test_client_is_recorded(self):
        query = self.factory.create_query()
        token = self.create_token()
        with patch("redash.handlers.base.record_event_task.delay") as record:
            self.api("GET", f"/api/queries/{query.id}", token)
            self.make_request("get", f"/api/queries/{query.id}")
        oauth_event, session_event = [call.args[0] for call in record.call_args_list]
        self.assertEqual(oauth_event["user_id"], self.factory.user.id)
        self.assertEqual(oauth_event["oauth_client_id"], self.oauth_client.id)
        self.assertEqual(oauth_event["oauth_client_name"], "Test Client")
        self.assertNotIn("oauth_client_id", session_event)
