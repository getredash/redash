import type { Page } from "@playwright/test";
import { VIEWER } from "../../support/env";
import { expect, type RedashApi, test, uniqueName } from "../../support/fixtures";
import { type Redirect, SampleOAuthClient } from "../../support/oauth-client";
import { byTest, createQueryViaApi } from "../../support/ui";
import { confirmDialog, createUser, loginAs, removeUser, submitLogin, type TestUser } from "../admin/helpers";

/**
 * Connects a sample application (support/oauth-client.ts) to Redash with OAuth, and uses the API with it.
 *
 * Redash loads the application's details from its client ID, which is a public address: hence @internet. All tests
 * are in one file so that they run in order, because one of them disables the application for everyone.
 */
const SCHEDULE = { interval: 3600, time: null, day_of_week: null, until: null };

let app: SampleOAuthClient;
let user: TestUser;
let page: Page;

test.beforeEach(async ({ api, browser, guard, baseURL }) => {
  app = await SampleOAuthClient.start(baseURL as string);
  user = await createUser(api, { prefix: "E2E OAuth" });
  page = await loginAs(browser, guard, baseURL, user);
});

test.afterEach(async ({ api }) => {
  await app?.stop();
  await removeUser(api, user.id);
});

/** Opens the page that asks for approval, and answers it. */
async function decide(on: Page, scope: string, button: "OAuthAllow" | "OAuthDeny" = "OAuthAllow") {
  const attempt = app.connect(scope);
  await on.goto(attempt.url);
  await byTest(on, button).click();
  return { ...attempt, answer: await attempt.redirect };
}

/** Connects the application as the user of the page. */
async function connect(on: Page, scope: string): Promise<{ answer: Redirect; verifier: string }> {
  const { answer, verifier } = await decide(on, scope);
  expect((await app.redeem(answer.code, verifier)).status).toBe(200);
  return { answer, verifier };
}

async function expectInvalidToken() {
  const { status, challenge } = await app.request("GET", "/api/users/me");
  expect(status).toBe(401);
  expect(challenge).toContain('error="invalid_token"');
}

async function expectMissingScope(scope: string, method: string, path: string, data?: unknown) {
  const { status, challenge } = await app.request(method, path, { data });
  expect(status, `${method} ${path}`).toBe(403);
  expect(challenge, `${method} ${path}`).toContain(`error="insufficient_scope", scope="${scope}"`);
}

const connections = (on: Page) => byTest(on, "ConnectedApplications");
const revokeButton = (on: Page) => connections(on).getByRole("button", { name: /^Revoke access of/ });

/** The application in the admin's list, found by its address. */
async function findClient(api: RedashApi) {
  const clients: any[] = await api.get("/api/oauth/clients");
  return clients.find((client) => client.client_id === app.clientId);
}

test.describe("Connecting an application @internet", () => {
  test("a user who isn't signed in signs in, approves, and the application runs a query as them", async ({
    anonPage,
    seed,
  }) => {
    const attempt = app.connect("read execute");
    await anonPage.goto(attempt.url);
    await expect(anonPage).toHaveURL(/\/login/);
    await submitLogin(anonPage, user.email, user.password);

    await expect(byTest(anonPage, "OAuthScopes").getByRole("listitem")).toHaveText([
      "See your name and email address",
      /^View queries, dashboards/,
      /^Run queries/,
    ]);
    const body = anonPage.locator("body");
    await expect(body).toContainText(user.email);
    await expect(body).toContainText(new URL(app.clientId).host);
    await expect(body).toContainText("application on this computer");
    await byTest(anonPage, "OAuthAllow").click();
    await expect(anonPage.getByText("return to the sample application")).toBeVisible();

    const answer = await attempt.redirect;
    expect(answer.state).toBe(attempt.state);
    expect(answer.iss).toBe(app.metadata.issuer);
    const { status, body: tokens } = await app.redeem(answer.code, attempt.verifier);
    expect(status).toBe(200);
    expect(tokens).toMatchObject({ token_type: "Bearer", scope: "read execute" });

    const me = await app.request("GET", "/api/users/me");
    expect(me.body).toEqual({ id: user.id, name: user.name, email: user.email });
    const { rows } = await app.runQuery(seed.dataSources.postgres, "select 6 * 7 as answer");
    expect(rows).toEqual([{ answer: 42 }]);
  });

  test("denying sends the user back without giving access", async () => {
    const { answer, state } = await decide(page, "read", "OAuthDeny");
    expect(answer).toMatchObject({ error: "access_denied", state });
    expect(answer.code).toBeUndefined();
    await page.goto("/users/me");
    await expect(connections(page)).toContainText("No applications have access to your account.");
  });

  test("a request that sends the user somewhere else is refused", async () => {
    const attempt = app.connect("read", { redirect_uri: "https://example.com/callback" });
    const response = await page.goto(attempt.url);
    expect(response?.status()).toBe(400);
    await expect(page.locator("body")).toContainText("The redirect URI is not registered for this client.");
    await expect(byTest(page, "OAuthAllow")).toHaveCount(0);
  });

  test("a code only works once, and only for whoever asked for it", async () => {
    const first = await decide(page, "read");
    const stolen = await app.redeem(first.answer.code, "x".repeat(43));
    expect([stolen.status, stolen.body.error]).toEqual([400, "invalid_grant"]);

    const second = await connect(page, "read");
    expect((await app.request("GET", "/api/users/me")).status).toBe(200);
    const again = await app.redeem(second.answer.code, second.verifier);
    expect([again.status, again.body.error]).toEqual([400, "invalid_grant"]);
    await expectInvalidToken();
  });
});

test.describe("What a connected application can do @internet", () => {
  test("read: looks at queries, but can't run or change them", async ({ api, seed }) => {
    const name = uniqueName("E2E OAuth query");
    const query = await createQueryViaApi(api, { name, sql: "select 1", dataSourceId: seed.dataSources.postgres });
    await connect(page, "read");

    const { status, body } = await app.request("GET", `/api/queries/${query.id}`);
    expect([status, body.name]).toEqual([200, name]);
    expect(body.api_key).toBeNull();
    const run = { data_source_id: seed.dataSources.postgres, query: "select 1", max_age: 0 };
    await expectMissingScope("execute", "POST", "/api/query_results", run);
    await expectMissingScope("write", "POST", `/api/queries/${query.id}`, { name: "Changed" });
    await expectMissingScope("write", "DELETE", `/api/queries/${query.id}`);
  });

  test("execute: runs queries, but can't look at anything", async ({ seed }) => {
    await connect(page, "execute");
    const data = { data_source_id: seed.dataSources.postgres, query: "select 1", max_age: 0, parameters: {} };
    expect((await app.request("POST", "/api/query_results", { data })).status).toBe(200);
    await expectMissingScope("read", "GET", "/api/queries");
  });

  test("write: creates and changes queries, but can't schedule them", async ({ api, seed }) => {
    await connect(page, "write");
    const name = uniqueName("E2E OAuth created");
    const data = { name, query: "select 1", data_source_id: seed.dataSources.postgres, options: {}, schedule: null };
    const created = await app.request("POST", "/api/queries", { data });
    expect(created.status).toBe(200);

    const path = `/api/queries/${created.body.id}`;
    expect((await app.request("POST", path, { data: { name: `${name} 2` } })).status).toBe(200);
    expect(await api.get(path)).toMatchObject({ name: `${name} 2`, user: { id: user.id } });
    await expectMissingScope("execute", "POST", path, { schedule: SCHEDULE });
    await expectMissingScope("read", "GET", path);
  });

  test("never more than the user, nor administration, even for an admin", async ({ page: adminPage, api, seed }) => {
    await connect(adminPage, "read execute write");
    for (const [method, path] of [
      ["GET", "/api/users"],
      ["GET", `/api/users/${seed.adminId}`],
      ["POST", `/api/users/${user.id}/disable`],
      ["GET", `/api/data_sources/${seed.dataSources.postgres}`],
      ["GET", "/api/settings/organization"],
      ["POST", `/api/users/${seed.adminId}/regenerate_api_key`],
      ["GET", "/api/oauth/clients"],
    ]) {
      const { status, body } = await app.request(method, path, method === "POST" ? { data: {} } : {});
      expect([status, body.message], `${method} ${path}`).toEqual([
        403,
        "This isn't available with an OAuth access token.",
      ]);
    }
    expect((await api.get(`/api/users/${user.id}`)).is_disabled).toBe(false);
  });

  test("a user who may only view a data source can't run queries on it through an application", async ({
    viewerPage,
    seed,
  }) => {
    await connect(viewerPage, "read execute");
    expect((await app.request("GET", "/api/users/me")).body.email).toBe(VIEWER.email);
    const data = { data_source_id: seed.dataSources.postgres, query: "select 1", max_age: 0, parameters: {} };
    const { status, challenge } = await app.request("POST", "/api/query_results", { data });
    expect([status, challenge]).toEqual([403, ""]);
  });
});

test.describe("Keeping and ending access @internet", () => {
  test("refreshing replaces both tokens, and using an old one again ends the access", async () => {
    await connect(page, "read");
    const old = app.tokens?.refresh_token;
    const { status, body } = await app.refresh();
    expect(status).toBe(200);
    expect(body.refresh_token).not.toBe(old);
    expect((await app.request("GET", "/api/users/me")).status).toBe(200);

    const reused = await app.refresh(old);
    expect([reused.status, reused.body.error]).toEqual([400, "invalid_grant"]);
    await expectInvalidToken();
    expect((await app.refresh()).status).toBe(400);
  });

  test("the application gives up its access", async () => {
    await connect(page, "read");
    expect(await app.revoke(app.tokens?.refresh_token || "")).toBe(200);
    await expectInvalidToken();
    await page.goto("/users/me");
    await expect(connections(page)).toContainText("No applications have access to your account.");
  });

  test("the user revokes the access on the account page", async () => {
    await connect(page, "read execute");
    await page.goto("/users/me");
    await expect(connections(page)).toContainText(new URL(app.clientId).host);
    await expect(connections(page)).toContainText("execute, read");
    await revokeButton(page).click();
    await confirmDialog(page).getByRole("button", { name: "Revoke" }).click();
    await expect(connections(page)).toContainText("No applications have access to your account.");
    await expectInvalidToken();
    expect((await app.refresh()).status).toBe(400);
  });

  test("an admin disables the application and enables it again", async ({ page: adminPage, api }) => {
    await connect(page, "read");
    const { id, name } = await findClient(api);
    const row = adminPage.locator("tr").filter({ hasText: new URL(app.clientId).host });
    try {
      await adminPage.goto("/applications");
      await row.getByRole("button", { name: "Disable" }).click();
      await confirmDialog(adminPage).getByRole("button", { name: "Disable" }).click();
      await expect(row.getByRole("button", { name: "Enable" })).toBeVisible();
      await expectInvalidToken();
      expect((await page.goto(app.connect("read").url))?.status()).toBe(400);
      await expect(byTest(page, "OAuthAllow")).toHaveCount(0);
      await page.goto("/users/me");
      await expect(connections(page)).toContainText(`${name} (disabled by an admin)`);
      await expect(revokeButton(page)).toBeVisible();

      await row.getByRole("button", { name: "Enable" }).click();
      await expect(row.getByRole("button", { name: "Disable" })).toBeVisible();
      expect((await app.request("GET", "/api/users/me")).status).toBe(200);
    } finally {
      await api.delete(`/api/oauth/clients/${id}/disable`);
    }
  });

  test("disabling the user ends the access", async ({ api }) => {
    await connect(page, "read");
    await api.post(`/api/users/${user.id}/disable`);
    await expectInvalidToken();
    expect((await app.refresh()).status).toBe(400);
  });
});
