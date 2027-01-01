import secrets

from click import BadParameter, Choice, ClickException, argument, option
from flask.cli import AppGroup
from sqlalchemy.orm.exc import NoResultFound

from redash import models, settings
from redash.models.oauth import OAuthClient, hash_secret, validate_redirect_uri

manager = AppGroup(help="OAuth clients management commands.")

org_option = option(
    "--org", "organization", default="default", help="The slug of the organization (default: default)."
)


def get_org(slug):
    org = models.Organization.get_by_slug(slug)
    if org is None:
        raise BadParameter(f"No organization with slug {slug}.")
    return org


def get_client(client_id, organization):
    try:
        return OAuthClient.query.filter(
            OAuthClient.org == get_org(organization), OAuthClient.client_id == client_id
        ).one()
    except NoResultFound:
        raise ClickException(f"No OAuth client with ID {client_id}.")


@manager.command(name="create")
@argument("name")
@option(
    "--redirect-uri",
    "redirect_uris",
    multiple=True,
    required=True,
    help="Where to send users after they approve the client. Can be used more than once.",
)
@option(
    "--scope",
    "scopes",
    multiple=True,
    type=Choice(list(settings.OAUTH_SERVER_SCOPES)),
    help="A scope the client may ask for. Can be used more than once (default: all of them).",
)
@option(
    "--confidential",
    is_flag=True,
    help="Create a client secret, for applications that can keep one. Leave out for desktop, command line and browser applications.",
)
@org_option
def create(name, redirect_uris, scopes, confidential, organization):
    """
    Register an OAuth client named NAME.
    """
    for redirect_uri in redirect_uris:
        try:
            validate_redirect_uri(redirect_uri)
        except ValueError as e:
            raise BadParameter(str(e))

    client_secret = secrets.token_urlsafe(32) if confidential else None
    client = OAuthClient(
        org=get_org(organization),
        client_id=secrets.token_urlsafe(16),
        client_secret_hash=hash_secret(client_secret) if client_secret else None,
        name=name,
        redirect_uris=list(redirect_uris),
        scopes=list(scopes or settings.OAUTH_SERVER_SCOPES),
    )
    models.db.session.add(client)
    models.db.session.commit()

    print(f"Client ID: {client.client_id}")
    if client_secret:
        print(f"Client secret: {client_secret}")
        print("Save the secret now, it can't be shown again.")


@manager.command(name="list")
@org_option
def list_command(organization):
    """List the OAuth clients of an organization."""
    clients = OAuthClient.query.filter(OAuthClient.org == get_org(organization)).order_by(OAuthClient.name)
    for i, client in enumerate(clients):
        if i > 0:
            print("-" * 20)
        print(f"Name: {client.name}")
        print(f"Client ID: {client.client_id}")
        print(f"Type: {'confidential' if client.is_confidential else 'public'}")
        print(f"Redirect URIs: {', '.join(client.redirect_uris)}")
        print(f"Scopes: {', '.join(client.scopes)}")
        print(f"Enabled: {client.disabled_at is None}")


@manager.command(name="disable")
@argument("client_id")
@org_option
def disable(client_id, organization):
    """Stop the client CLIENT_ID, and the tokens it already has, from working."""
    client = get_client(client_id, organization)
    client.disabled_at = models.db.func.now()
    models.db.session.commit()
    print(f"Disabled {client.name}.")


@manager.command(name="enable")
@argument("client_id")
@org_option
def enable(client_id, organization):
    """Enable the client CLIENT_ID again."""
    client = get_client(client_id, organization)
    client.disabled_at = None
    models.db.session.commit()
    print(f"Enabled {client.name}.")


@manager.command(name="delete")
@argument("client_id")
@org_option
def delete(client_id, organization):
    """Delete the client CLIENT_ID, along with everything users approved for it."""
    client = get_client(client_id, organization)
    models.db.session.delete(client)
    models.db.session.commit()
    print(f"Deleted {client.name}.")
