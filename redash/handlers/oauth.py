from flask_restful import abort

from redash.handlers.base import BaseResource, get_object_or_404
from redash.models import db
from redash.models.oauth import OAuthClient, OAuthGrant
from redash.permissions import require_admin
from redash.utils import utcnow


def serialize_client(client):
    return {
        "id": client.id,
        "client_id": client.client_id,
        "name": client.name,
        "is_self_described": client.is_self_described,
        "is_disabled": client.disabled_at is not None,
        "redirect_uris": client.redirect_uris,
        "created_at": client.created_at,
    }


class OAuthConnectionListResource(BaseResource):
    def get(self):
        """The applications that the current user approved, including disabled ones, as they can be enabled again."""
        if self.current_user.is_api_user():
            return []

        connections = {}
        for grant in OAuthGrant.connected().filter(OAuthGrant.user_id == self.current_user.id):
            # Connecting an application again adds another grant.
            connection = connections.setdefault(
                grant.client_id,
                {**serialize_client(grant.client), "scopes": [], "connected_at": grant.created_at},
            )
            connection["scopes"] = sorted({*connection["scopes"], *grant.scopes})
            connection["connected_at"] = min(connection["connected_at"], grant.created_at)
        return sorted(connections.values(), key=lambda c: c["name"].lower())


class OAuthConnectionResource(BaseResource):
    def delete(self, client_id):
        """Stop an application from accessing the current user's account."""
        if self.current_user.is_api_user():
            abort(403)

        client = get_object_or_404(OAuthClient.get_by_id_and_org, client_id, self.current_org)
        grants = OAuthGrant.query.filter(
            OAuthGrant.client_id == client.id,
            OAuthGrant.user_id == self.current_user.id,
            OAuthGrant.revoked_at.is_(None),
        )
        for grant in grants:
            grant.revoke()
        db.session.commit()

        self.record_event(
            {
                "action": "revoke",
                "object_id": client.id,
                "object_type": "oauth_client",
                "client_name": client.name,
            }
        )


class OAuthClientListResource(BaseResource):
    @require_admin
    def get(self):
        clients = OAuthClient.query.filter(OAuthClient.org == self.current_org).order_by(OAuthClient.name)
        users_count = dict(
            OAuthGrant.connected()
            .filter(OAuthClient.disabled_at.is_(None))
            .with_entities(OAuthGrant.client_id, db.func.count(OAuthGrant.user_id.distinct()))
            .group_by(OAuthGrant.client_id)
        )
        return [{**serialize_client(client), "users_count": users_count.get(client.id, 0)} for client in clients]


class OAuthClientDisableResource(BaseResource):
    def update(self, client_id, disabled_at, action):
        client = get_object_or_404(OAuthClient.get_by_id_and_org, client_id, self.current_org)
        client.disabled_at = disabled_at
        db.session.commit()

        self.record_event(
            {
                "action": action,
                "object_id": client.id,
                "object_type": "oauth_client",
                "client_name": client.name,
            }
        )
        return serialize_client(client)

    @require_admin
    def post(self, client_id):
        return self.update(client_id, utcnow(), "disable")

    @require_admin
    def delete(self, client_id):
        return self.update(client_id, None, "enable")
