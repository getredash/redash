from urllib.parse import quote

from sqlalchemy import func, select, text

from redash.models import ApiKey, DataSourceGroup, SearchDocument, db
from redash.models.search import (
    create_title_index,
    install_trigram_extension,
    request_rebuild,
)
from redash.search import parse
from redash.tasks import fill_search_index
from tests import BaseTestCase


class SearchTestCase(BaseTestCase):
    def search(self, term, user=None, org=None, **params):
        query = "".join(f"&{name}={value}" for name, value in params.items())
        rv = self.make_request("get", f"/api/search?q={quote(term)}{query}", user=user, org=org)
        self.assertEqual(200, rv.status_code, rv.data)
        return rv.json["results"]

    def found(self, term, **kwargs):
        return [(result["type"], result["id"]) for result in self.search(term, **kwargs)]


class TestSearch(SearchTestCase):
    def test_finds_all_types(self):
        query = self.factory.create_query(name="Revenue query", tags=["finance"])
        dashboard = self.factory.create_dashboard(name="Revenue dashboard")
        alert = self.factory.create_alert(name="Revenue alert", query_rel=query)

        results = {result["type"]: result for result in self.search("revenue")}

        user = {"id": self.factory.user.id, "name": self.factory.user.name}
        data_source = {"id": query.data_source.id, "name": query.data_source.name}
        common = {"snippet": None, "is_draft": False, "user": user}
        for result in results.values():
            self.assertTrue(result.pop("updated_at"))
        self.assertEqual(
            {
                "query": {
                    **common,
                    "type": "query",
                    "id": query.id,
                    "name": "Revenue query",
                    "tags": ["finance"],
                    "data_source": data_source,
                },
                "dashboard": {
                    **common,
                    "type": "dashboard",
                    "id": dashboard.id,
                    "name": "Revenue dashboard",
                    "tags": [],
                    "data_source": None,
                },
                "alert": {
                    **common,
                    "type": "alert",
                    "id": alert.id,
                    "name": "Revenue alert",
                    "tags": [],
                    "data_source": data_source,
                },
            },
            results,
        )

    def test_ranking(self):
        in_sql = self.factory.create_query(query_text="SELECT revenue, revenue, revenue FROM revenue")
        in_text_box = self.factory.create_dashboard(name="One")
        self.factory.create_widget(dashboard=in_text_box, visualization=None, text="revenue")
        in_description = self.factory.create_query(description="revenue")
        in_name = self.factory.create_dashboard(name="Revenue")

        expected = [
            ("dashboard", in_name.id),
            ("query", in_description.id),
            ("dashboard", in_text_box.id),
            ("query", in_sql.id),
        ]
        self.assertEqual(expected, self.found("revenue"))
        self.assertEqual(expected[:2], self.found("revenue", limit=2))

    def test_recently_updated_first_when_equal(self):
        first = self.factory.create_query(name="Revenue")
        second = self.factory.create_query(name="Revenue")
        self.assertEqual([("query", second.id), ("query", first.id)], self.found("revenue"))

        first.description = "Changed"
        db.session.commit()
        self.assertEqual([("query", first.id), ("query", second.id)], self.found("revenue"))

    def test_types(self):
        query = self.factory.create_query(name="Revenue")
        dashboard = self.factory.create_dashboard(name="Revenue")
        alert = self.factory.create_alert(name="Revenue", query_rel=query)

        self.assertEqual([("dashboard", dashboard.id)], self.found("revenue", types="dashboard"))
        self.assertCountEqual([("query", query.id), ("alert", alert.id)], self.found("revenue", types="query,alert"))

    def test_invalid_parameters(self):
        for params in ("types=user", "types=query,user", "limit=0", "limit=51", "limit=-1"):
            rv = self.make_request("get", f"/api/search?q=a&{params}")
            self.assertEqual(400, rv.status_code, params)

    def test_nothing_to_search_for(self):
        self.factory.create_query(name="Revenue")

        self.assertEqual([], self.make_request("get", "/api/search").json["results"])
        for term in (
            "",
            " ",
            "'",
            '""',
            "or",
            "-",
            "-foo",
            "%",
            "\\",
            "a\0",
            "\ud83d\ude00".encode("utf-16", "surrogatepass").decode("utf-16"),
            "x" * 5000,
        ):
            self.assertEqual([], self.search(term), repr(term))

    def test_syntax_characters_are_only_separators(self):
        query = self.factory.create_query(name="a b")

        for term in ("a & b", "a | b", "!a b", "a:* b", "(a b", "'a' b\\", "a <-> b", "a%b", "a\tb"):
            self.assertEqual([("query", query.id)], self.found(term), term)

    def test_matching(self):
        query = self.factory.create_query(
            name="Weekly revenue", description="foo barista", query_text="SELECT * FROM public.users"
        )
        item = [("query", query.id)]

        for term in (
            "users",
            "public.users",
            "public.us",
            "rev",
            "REVENUE",
            "revenue weekly",
            "weekly users",
            "foo bar",
            '"foo barista"',
            '"public.users"',
            '"foo ba',
            "missing or users",
            "missing OR users",
            "or users or",
            "users -missing",
            'users -"foo bar"',
        ):
            self.assertEqual(item, self.found(term), term)

        for term in (
            '"foo bar"',
            '"weekly rev"',
            "users missing",
            "users -weekly",
            'users -"foo barista"',
            "users.public",
        ):
            self.assertEqual([], self.found(term), term)

    def test_only_excluded_alternatives_are_ignored(self):
        self.assertEqual(1, len(parse("a or -b")))

    def test_indexing(self):
        self.assertTrue(self.make_request("get", "/api/search?q=a").json["indexing"])

        fill_search_index()

        self.assertFalse(self.make_request("get", "/api/search?q=a").json["indexing"])


class TestTitles(SearchTestCase):
    """Typos and parts of words, with the pg_trgm extension."""

    def setUp(self):
        super().setUp()
        install_trigram_extension(db.session.connection())
        create_title_index(db.session.connection())
        db.session.commit()

    def test_finds_typos_and_parts_of_words(self):
        revenue = self.factory.create_query(name="Weekly revenue by region")
        hebrew = self.factory.create_dashboard(name="ההכנסות השבועיות")
        japanese = self.factory.create_query(name="月次売上レポート")
        self.factory.create_query(name="Active users")

        for term, item in (
            ("revnue", ("query", revenue.id)),
            ("weekly revnue", ("query", revenue.id)),
            ("venue", ("query", revenue.id)),
            ("venue week", ("query", revenue.id)),
            ("הכנסות", ("dashboard", hebrew.id)),
            ("売上", ("query", japanese.id)),
            ("レポート", ("query", japanese.id)),
        ):
            self.assertEqual([item], self.found(term), term)

    def test_whole_words_come_first(self):
        inside = self.factory.create_query(name="Superusers")
        word = self.factory.create_query(query_text="SELECT * FROM users")
        # Only used when there's nothing better.
        self.factory.create_query(name="User usage")

        self.assertEqual([("query", word.id), ("query", inside.id)], self.found("users"))
        self.assertEqual([("query", word.id)], self.found("users", limit=1))

    def test_not_used_for_specific_searches(self):
        self.factory.create_query(name="Weekly revenue")

        for term in ('"venue"', '"revnue"', "venue -foo", "venue or foo", "nu", "revnue xy"):
            self.assertEqual([], self.found(term), term)

    def test_unrelated_words_arent_typos(self):
        self.factory.create_query(name="Weekly revenue")

        for term in ("weather", "monthly", "xyz"):
            self.assertEqual([], self.found(term), term)

    def test_checks_access(self):
        hidden = self.factory.create_data_source(group=self.factory.create_group())
        user = self.factory.create_user()
        self.factory.create_query(name="Weekly revenue", data_source=hidden)
        self.factory.create_query(name="Weekly revenue", is_draft=True)
        self.factory.create_dashboard(name="Weekly revenue", is_draft=True)
        db.session.commit()

        self.assertEqual([], self.found("venue", user=user))
        self.assertEqual([], self.found("revnue", user=user))

    def test_works_without_the_extension(self):
        query = self.factory.create_query(name="Weekly revenue")
        db.session.execute(text("DROP EXTENSION pg_trgm CASCADE"))
        db.session.commit()

        self.assertEqual([("query", query.id)], self.found("revenue"))
        self.assertEqual([], self.found("venue"))
        fill_search_index()
        self.assertEqual([], self.found("venue"))

        # Installed later by an admin.
        install_trigram_extension(db.session.connection())
        db.session.commit()
        fill_search_index()
        self.assertEqual([("query", query.id)], self.found("venue"))

    def test_extension_that_cant_be_installed(self):
        db.session.execute(text("DROP EXTENSION pg_trgm CASCADE"))
        db.session.execute(text("DROP ROLE IF EXISTS redash_test_limited"))
        db.session.execute(text("CREATE ROLE redash_test_limited"))
        db.session.execute(text("SET LOCAL ROLE redash_test_limited"))

        connection = db.session.connection()
        install_trigram_extension(connection)
        create_title_index(connection)

        # The transaction can still be used.
        self.assertFalse(connection.scalar(select(func.to_regclass("search_documents_title_trigram"))))
        db.session.rollback()

    def test_doesnt_log_errors(self):
        # The database metrics log an error for each statement that they can't find a table in.
        self.factory.create_query(name="Weekly revenue")

        with self.assertNoLogs(level="ERROR"):
            fill_search_index()
            request_rebuild()
            self.found("revnue")


class TestSnippet(SearchTestCase):
    def snippet(self, term):
        (result,) = self.search(term)
        return result["snippet"]

    def test_text_around_the_match(self):
        sql = (
            "SELECT "
            + ", ".join(f"column_{n}" for n in range(100))
            + "\nFROM public.users\nWHERE "
            + "x = 1 AND " * 100
        )
        self.factory.create_query(name="Name", description="A description", query_text=sql)

        self.assertIsNone(self.snippet("name"))
        self.assertEqual("A description", self.snippet("desc"))
        snippet = self.snippet("users")
        self.assertIn("FROM public.users WHERE x = 1", snippet)
        self.assertTrue(snippet.startswith("…") and snippet.endswith("…"))
        self.assertLessEqual(len(snippet), 202)
        self.assertIn("FROM public.users", self.snippet("public.users"))

    def test_matches_words_like_the_search_does(self):
        self.factory.create_query(description="superusers", query_text="SELECT * FROM dim_users")

        self.assertEqual("SELECT * FROM dim_users", self.snippet("users"))

    def test_dashboard_text_box(self):
        dashboard = self.factory.create_dashboard()
        self.factory.create_widget(dashboard=dashboard, visualization=None, text="About <b>revenue</b>")

        self.assertEqual("About <b>revenue</b>", self.snippet("revenue"))


class TestAccess(SearchTestCase):
    """Search never returns anything that the user can't open."""

    def setUp(self):
        super().setUp()
        factory = self.factory
        self.group = factory.create_group()
        self.other_group = factory.create_group()
        db.session.commit()
        self.owner = factory.create_user(group_ids=[factory.default_group.id, self.group.id])
        db.session.commit()

        self.items = {}
        for name, group in (("shared", factory.default_group), ("group", self.group), ("other", self.other_group)):
            data_source = factory.create_data_source(group=group, view_only=name == "group")
            query = factory.create_query(name=f"item {name}", data_source=data_source, user=self.owner)
            draft = factory.create_query(name=f"item {name}", data_source=data_source, user=self.owner, is_draft=True)
            factory.create_query(name=f"item {name}", data_source=data_source, user=self.owner, is_archived=True)
            visualization = factory.create_visualization(query_rel=query)
            dashboards = [
                factory.create_dashboard(name=f"item {name}", user=self.owner, **options)
                for options in ({}, {"is_draft": True}, {"is_archived": True})
            ]
            for dashboard in dashboards:
                factory.create_widget(dashboard=dashboard, visualization=visualization)
            alert = factory.create_alert(name=f"item {name}", query_rel=query, user=self.owner)
            self.items[name] = {
                "query": query,
                "draft_query": draft,
                "dashboard": dashboards[0],
                "draft_dashboard": dashboards[1],
                "alert": alert,
            }
        detached = factory.create_query(name="item detached", data_source=None, user=self.owner)
        factory.create_alert(name="item detached", query_rel=detached, user=self.owner)
        self.text_only = factory.create_dashboard(name="item", user=self.owner)
        db.session.commit()

    def ids(self, name, *types):
        return {(key.removeprefix("draft_"), self.items[name][key].id) for key in types}

    def visible(self, user, **kwargs):
        return set(self.found("item", user=user, limit=50, **kwargs))

    def test_each_role(self):
        published = ("query", "dashboard", "alert")
        everything = published + ("draft_query", "draft_dashboard")
        default = self.factory.default_group.id
        factory = self.factory
        roles = {
            "member": (factory.create_user(group_ids=[default]), self.ids("shared", *published)),
            "view only": (
                factory.create_user(group_ids=[default, self.group.id]),
                self.ids("shared", *published) | self.ids("group", *published),
            ),
            "owner": (
                self.owner,
                self.ids("shared", *everything) | self.ids("group", *everything)
                # Dashboards can always be opened by their owner, but not queries.
                | self.ids("other", "dashboard", "draft_dashboard") | {("dashboard", self.text_only.id)},
            ),
            "admin": (factory.create_admin(), self.ids("shared", *published)),
            "admin only": (factory.create_user(group_ids=[factory.admin_group.id]), set()),
            "no groups": (factory.create_user(group_ids=[]), set()),
        }
        db.session.commit()

        for role, (user, expected) in roles.items():
            with self.subTest(role):
                self.assertEqual(expected, self.visible(user))

    def test_only_returns_what_is_listed_and_can_be_opened(self):
        default = self.factory.default_group.id
        users = [
            self.owner,
            self.factory.create_admin(),
            self.factory.create_user(group_ids=[default]),
            self.factory.create_user(group_ids=[default, self.group.id]),
            self.factory.create_user(group_ids=[default, self.other_group.id]),
        ]
        db.session.commit()
        paths = {"query": "queries", "dashboard": "dashboards", "alert": "alerts"}

        for user in users:
            listed = set()
            for item_type, path in paths.items():
                response = self.make_request("get", f"/api/{path}?page_size=250", user=user).json
                items = response if item_type == "alert" else response["results"]
                listed |= {
                    (item_type, item["id"])
                    for item in items
                    # Leaves out what the factories add. The list of queries includes the drafts of others.
                    if item["name"].startswith("item")
                    and not (item_type == "query" and item["is_draft"] and item["user"]["id"] != user.id)
                }
            visible = self.visible(user)
            self.assertEqual(listed, visible)
            for item_type, item_id in visible:
                rv = self.make_request("get", f"/api/{paths[item_type]}/{item_id}", user=user)
                self.assertEqual(200, rv.status_code)

    def test_leaves_out_types_without_permission(self):
        for permission, item_type in (
            ("view_query", "query"),
            ("list_dashboards", "dashboard"),
            ("list_alerts", "alert"),
        ):
            group = self.factory.create_group(permissions=[permission])
            db.session.flush()
            db.session.add(DataSourceGroup(group=group, data_source=self.items["shared"]["query"].data_source))
            user = self.factory.create_user(group_ids=[group.id])
            db.session.commit()

            self.assertEqual(self.ids("shared", item_type), self.visible(user))
            self.assertEqual(set(), self.visible(user, types=",".join({"query", "dashboard", "alert"} - {item_type})))

    def test_changes_apply_at_once(self):
        user = self.factory.create_user(group_ids=[self.factory.default_group.id])
        db.session.commit()
        self.assertEqual(3, len(self.visible(user)))

        # Not through the app, so the search table isn't updated either.
        db.session.query(DataSourceGroup).filter(DataSourceGroup.group == self.factory.default_group).delete()
        db.session.commit()
        self.assertEqual(set(), self.visible(user))

    def test_checks_archived_and_deleted_items_themselves(self):
        documents = SearchDocument.__table__
        user = self.factory.create_user(group_ids=[self.factory.default_group.id])
        db.session.commit()
        rows = [dict(row) for row in db.session.execute(documents.select()).mappings()]
        query = self.items["shared"]["query"]
        query.archive()
        self.items["shared"]["dashboard"].is_archived = True
        db.session.commit()
        db.session.execute(documents.delete())
        db.session.execute(documents.insert(), rows)
        db.session.commit()

        self.assertEqual(set(), self.visible(user))

    def test_other_organization(self):
        org = self.factory.create_org()
        user = self.factory.create_user(org=org, group_ids=[self.factory.default_group.id])
        admin = self.factory.create_admin(org=org)
        db.session.commit()

        self.assertEqual(set(), self.visible(user, org=org))
        self.assertEqual(set(), self.visible(admin, org=org))

    def test_dashboard_isnt_found_by_hidden_queries(self):
        dashboard = self.items["shared"]["dashboard"]
        hidden = self.factory.create_query(
            name="classified", query_text="classified", data_source=self.items["other"]["query"].data_source
        )
        self.factory.create_widget(
            dashboard=dashboard, visualization=self.factory.create_visualization(query_rel=hidden, name="classified")
        )

        self.assertEqual([], self.found("classified"))

    def test_api_key_of_shared_dashboard(self):
        dashboard = self.items["shared"]["dashboard"]
        api_key = ApiKey.create_for_object(dashboard, self.owner)
        # In the same data source, but not on the dashboard.
        self.factory.create_query(name="item", data_source=self.items["shared"]["query"].data_source)
        db.session.commit()

        def search():
            return self.make_request("get", f"/api/search?q=item&api_key={api_key.api_key}", user=False)

        self.assertEqual(self.ids("shared", "query"), {(r["type"], r["id"]) for r in search().json["results"]})

        api_key.active = False
        db.session.commit()
        self.assertEqual(404, search().status_code)

    def test_requires_authentication(self):
        self.assertEqual(404, self.make_request("get", "/api/search?q=item", user=False).status_code)
