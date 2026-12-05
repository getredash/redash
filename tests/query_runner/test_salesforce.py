from collections import OrderedDict
from unittest import TestCase

import mock

from redash.query_runner import TYPE_INTEGER, TYPE_STRING
from redash.query_runner.salesforce import Salesforce

CONFIGURATION = {"username": "user", "password": "pwd", "token": "token"}


def record(**fields):
    return OrderedDict([("attributes", {"type": "Account"})] + list(fields.items()))


@mock.patch("redash.query_runner.salesforce.SimpleSalesforce")
class TestSalesforce(TestCase):
    def test_sandbox_uses_test_domain(self, simple_salesforce):
        Salesforce(dict(CONFIGURATION, sandbox=True))._get_sf()
        self.assertEqual("test", simple_salesforce.call_args.kwargs["domain"])

    def test_production_uses_default_domain(self, simple_salesforce):
        Salesforce(CONFIGURATION)._get_sf()
        self.assertIsNone(simple_salesforce.call_args.kwargs["domain"])

    def test_default_api_version(self, simple_salesforce):
        Salesforce(CONFIGURATION)._get_sf()
        self.assertEqual("38.0", simple_salesforce.call_args.kwargs["version"])

    def test_count_query_returns_server_total(self, simple_salesforce):
        sf = simple_salesforce.return_value
        sf.query.return_value = {"totalSize": 42, "done": True, "records": []}

        data, error = Salesforce(CONFIGURATION).run_query("SELECT COUNT() FROM Account", None)

        self.assertIsNone(error)
        self.assertEqual([{"name": "Count", "friendly_name": "Count", "type": TYPE_INTEGER}], data["columns"])
        self.assertEqual([{"Count": 42}], data["rows"])

    def test_follows_next_records_url(self, simple_salesforce):
        sf = simple_salesforce.return_value
        sf.query.return_value = {
            "totalSize": 2,
            "done": False,
            "nextRecordsUrl": "/services/data/v38.0/query/01g-2000",
            "records": [record(Name="first")],
        }
        sf.query_more.return_value = {"totalSize": 2, "done": True, "records": [record(Name="second")]}
        sf.Account.describe.return_value = {"fields": [{"name": "Name", "type": "string"}]}

        data, error = Salesforce(CONFIGURATION).run_query("SELECT Name FROM Account", None)

        self.assertIsNone(error)
        sf.query_more.assert_called_once_with("/services/data/v38.0/query/01g-2000", identifier_is_url=True)
        self.assertEqual([{"name": "Name", "friendly_name": "Name", "type": TYPE_STRING}], data["columns"])
        self.assertEqual([{"Name": "first"}, {"Name": "second"}], data["rows"])


CLIENT_CREDENTIALS_CONFIGURATION = {
    "client_id": "consumer-key",
    "client_secret": "consumer-secret",
    "domain": "mycompany.my",
}


@mock.patch("redash.query_runner.salesforce.SimpleSalesforce")
class TestSalesforceClientCredentials(TestCase):
    def test_connects_with_client_credentials_on_my_domain(self, simple_salesforce):
        Salesforce(CLIENT_CREDENTIALS_CONFIGURATION)._get_sf()

        simple_salesforce.assert_called_once_with(
            consumer_key="consumer-key",
            consumer_secret="consumer-secret",
            domain="mycompany.my",
            version="38.0",
        )

    def test_takes_precedence_over_password(self, simple_salesforce):
        Salesforce(dict(CONFIGURATION, **CLIENT_CREDENTIALS_CONFIGURATION))._get_sf()

        self.assertNotIn("username", simple_salesforce.call_args.kwargs)
        self.assertEqual("consumer-key", simple_salesforce.call_args.kwargs["consumer_key"])

    def test_empty_client_credentials_fields_keep_password_login(self, simple_salesforce):
        Salesforce(dict(CONFIGURATION, client_id="", client_secret="", domain=""))._get_sf()

        self.assertEqual("user", simple_salesforce.call_args.kwargs["username"])
        self.assertNotIn("consumer_key", simple_salesforce.call_args.kwargs)

    def test_password_login_without_security_token(self, simple_salesforce):
        Salesforce({"username": "user", "password": "pwd"})._get_sf()

        self.assertEqual("", simple_salesforce.call_args.kwargs["security_token"])

    def test_no_credentials_at_all_explains_both_options(self, simple_salesforce):
        with self.assertRaisesRegex(Exception, "set username and password, or client_id, client_secret and domain"):
            Salesforce({})._get_sf()

        simple_salesforce.assert_not_called()

    def test_incomplete_client_credentials_name_the_missing_fields(self, simple_salesforce):
        configuration = dict(CONFIGURATION, client_id="consumer-key", client_secret="", domain="mycompany.my")

        with self.assertRaisesRegex(Exception, "Missing Salesforce client credentials: client_secret"):
            Salesforce(configuration)._get_sf()

        simple_salesforce.assert_not_called()

    def test_domain_that_is_not_a_host_name_is_rejected(self, simple_salesforce):
        for domain in ("attacker.example/x?", "mycompany.my\n"):
            with self.subTest(domain=domain):
                with self.assertRaisesRegex(Exception, "Invalid Salesforce domain"):
                    Salesforce(dict(CLIENT_CREDENTIALS_CONFIGURATION, domain=domain))._get_sf()

        simple_salesforce.assert_not_called()

    def test_generic_login_domains_are_rejected(self, simple_salesforce):
        for domain in ("login", "test", "LOGIN", "login.salesforce.com", "mycompany.my.salesforce.com"):
            with self.subTest(domain=domain):
                with self.assertRaisesRegex(Exception, "My Domain"):
                    Salesforce(dict(CLIENT_CREDENTIALS_CONFIGURATION, domain=domain))._get_sf()

        simple_salesforce.assert_not_called()


class TestSalesforceConfigurationSchema(TestCase):
    def test_password_fields_are_optional(self):
        self.assertNotIn("required", Salesforce.configuration_schema())

    def test_client_secret_is_secret(self):
        self.assertIn("client_secret", Salesforce.configuration_schema()["secret"])
