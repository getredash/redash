---
title: OAuth Server
description: Let users give other applications access to Redash without sharing an API key
---

Redash can act as an OAuth 2.1 authorization server. Users approve an
application on a Redash page, and the application gets its own access, which is
limited to what the user approved and can be revoked without affecting anything
else.

This is unrelated to signing in to Redash with Google or another OpenID Connect
provider.

## Configuration

The OAuth server is on when the `REDASH_HOST` environment variable is the public address
of your Redash instance, such as `https://redash.example.com`. It must use HTTPS (except
for `localhost`) and can't have a path. With any other address, or without one, the OAuth
server is off and the rest of Redash works as usual.

To turn it off, set `REDASH_OAUTH_SERVER_ENABLED` to `false`. With `true`, Redash doesn't
start unless `REDASH_HOST` is suitable.

Redash creates the tables it needs when you run database migrations as part of the
upgrade.

If Redash is behind a proxy that requires users to sign in, applications also need to
reach `/api`, `/oauth/token`, `/oauth/revoke`,
`/.well-known/oauth-authorization-server` and
`/.well-known/oauth-protected-resource/api` without going through that sign in. With
multiple organizations, these are different for each one:

- `/<organization slug>/api`, `/<organization slug>/oauth/token` and
  `/<organization slug>/oauth/revoke`
- `/.well-known/oauth-authorization-server/<organization slug>`
- `/.well-known/oauth-protected-resource/<organization slug>/api`

## Connecting applications

Applications that publish their details at an HTTPS address, and use that address as
their client ID, don't have to be registered. Any user can connect one, by approving it
on a page that shows where its details come from. This is how applications such as
Claude Code, Visual Studio Code and ChatGPT identify themselves.

Redash loads the details from that address when a user is asked to approve the
application. This needs access to the internet, and doesn't work with addresses in a
private network unless `REDASH_ENFORCE_PRIVATE_IP_BLOCK` is `false`.

Applications show up in the list of applications once a user approves them, and can be
disabled like any other. A disabled application can't be connected again until it's
enabled.

## Registering applications

Other applications have to be registered, with the address they send users back to:

```
python manage.py oauth_clients create "My App" --redirect-uri https://app.example.com/callback --confidential
```

This prints the client ID and secret to configure in the application. The secret isn't
shown again.

- Leave out `--confidential` for applications that can't keep a secret, such as
  desktop and command line applications. Applications that run entirely in the browser
  aren't supported, because Redash doesn't accept their requests from other sites.
- Redirect URIs must use HTTPS, or HTTP with `localhost`, `127.0.0.1` or `[::1]`. The
  port of local addresses is ignored, because these applications usually pick any
  port that's free.
- Use `--scope` to limit what the application may ask for.
- Use `--org` if you have multiple organizations.

## Reviewing applications

Admins can see all applications under **Settings > Applications**, along with how many
users currently give each one access, and disable the ones that shouldn't be used. This
stops the access users already gave the application, and keeps users from connecting it
again. Enabling it again also restores access that hasn't expired, unless the user
revoked it in the meantime.

The `list`, `disable`, `enable` and `delete` commands of `oauth_clients` do the same from
the command line. Don't use `delete` to keep out an application that connects without
being registered, because users can connect it again.

Users can see the applications they connected on their account page, and revoke their
access.

## Scopes

| Scope     | Access                                                                    |
| --------- | ------------------------------------------------------------------------- |
| `read`    | View queries, dashboards, alerts, query results and data source schemas   |
| `execute` | Run queries, which can also change data if the data source allows it      |
| `write`   | Create and change queries, dashboards and alerts                          |

An application never gets more access than the user who approved it. Without a scope
in its request, it gets `read`. With any scope, it can also see the user's name and email
address.

Some details to be aware of:

- An application that runs queries usually needs both `read` and `execute`, because
  reading the results takes `read`.
- Queries that run on a schedule are another way to run queries. Setting a schedule, or
  changing the query text, data source or options of a query that has one, takes both
  `write` and `execute`.
- The rest of the API isn't available to applications, whatever the user's own
  permissions are. This includes managing users, groups, data sources, alert
  destinations and settings, sharing dashboards, and changing who can edit a query or
  dashboard.
- Applications never get API keys or the public URLs of shared dashboards, as these would
  keep working after the application's access is revoked.

What an application does is recorded in Redash's events under the user's name, along
with the application's ID and name.

## Details for application developers

- To let users connect your application without registering it, publish a
  [client ID metadata document](https://datatracker.ietf.org/doc/draft-ietf-oauth-client-id-metadata-document/)
  of up to 10 KB, and use its address as the client ID. It has to list `redirect_uris`
  that follow the rules above, and allow `none` as its token endpoint authentication
  method. Redash doesn't follow redirects and can keep the document for up to an hour.
- The endpoints are listed at `/.well-known/oauth-authorization-server`. With
  multiple organizations, add the organization's slug to the end of the URL.
- Send the access token to the [API](/help/user-guide/integrations-and-api/api) in the
  `Authorization: Bearer <token>` header. It isn't accepted in the URL.
- To show which account your application is connected to, use `/api/users/me`. It returns
  the user's `id`, `name` and `email`, and works with every scope. With multiple
  organizations, API addresses start with the organization's slug:
  `/<organization slug>/api/users/me`.
- A `401` response means that the token is invalid, expired or revoked. A `403` response
  with a `WWW-Authenticate` header names the scope that's missing.
- The API's own metadata is at `/.well-known/oauth-protected-resource/api`. With multiple
  organizations, the organization's slug goes before `/api`.
- Only the authorization code flow is supported. PKCE with `S256` is always required.
- Access tokens are valid for an hour by default. Every use of a refresh token
  returns a new one. Using a refresh token twice revokes the access altogether, so
  store the new one before using it.
