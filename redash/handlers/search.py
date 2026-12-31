from flask import request
from flask_restful import abort

from redash import search
from redash.handlers.base import BaseResource
from redash.models.search import is_complete

DEFAULT_LIMIT = 20
MAX_LIMIT = 50


class SearchResource(BaseResource):
    def get(self):
        """
        Search queries, dashboards and alerts.

        Only returns what the user can open, and leaves out types that the user isn't allowed to list.
        Drafts of other users aren't returned.

        :qparam string q: What to search for. Supports "exact text", -excluded and `or`
        :qparam string types: Comma separated types to search: query, dashboard, alert. All by default
        :qparam number limit: Number of results to return (1-50, 20 by default)

        :>json boolean indexing: Whether existing items are still being added to the search index, so some may be missing
        :>json array results: The best matches, best first

        Result structure:

        :>json string type: query, dashboard or alert
        :>json number id:
        :>json string name:
        :>json string snippet: Plain text around the match in the description, text boxes or SQL. Null if only the name or tags match
        :>json array tags:
        :>json boolean is_draft:
        :>json object user: ID and name of the owner
        :>json object data_source: ID and name of the data source. Null for dashboards
        :>json string updated_at: ISO format timestamp
        """
        term = request.args.get("q", "").strip()
        types = [name for value in request.args.getlist("types") for name in value.split(",") if name]
        limit = request.args.get("limit", DEFAULT_LIMIT, type=int)

        unknown_types = [name for name in types if name not in search.PERMISSIONS]
        if unknown_types:
            abort(400, message="Unknown types: {}.".format(", ".join(unknown_types)))
        if not 1 <= limit <= MAX_LIMIT:
            abort(400, message=f"Limit is out of range (1-{MAX_LIMIT}).")

        results = []
        if term:
            results = search.search(term, self.current_org, self.current_user, types, limit)
            self.record_event({"action": "search", "object_type": "all", "term": term})

        return {"indexing": not is_complete(), "results": results}
