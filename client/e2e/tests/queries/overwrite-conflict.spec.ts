import type { Page } from "@playwright/test";
import { ui } from "../../support/components";
import { expect, type RedashApi, test, uniqueName } from "../../support/fixtures";
import { knownIssue } from "../../support/known-issues";
import { createQueryViaApi, setSql, toast } from "../../support/ui";
import { openQuerySource, saveButton } from "./helpers";

const confirm = (page: Page) => page.locator(ui.confirm.root).filter({ hasText: "Overwrite Query" });

test.describe("Saving a query that was changed elsewhere in the meantime", () => {
  let queryId: number;
  const storedSql = async (api: RedashApi) => (await api.get(`/api/queries/${queryId}`)).query;

  test.beforeEach(async ({ api, seed }) => {
    const query = await createQueryViaApi(api, {
      name: uniqueName("Q overwrite"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 'original' as v",
      run: false,
    });
    queryId = query.id;
  });
  test.afterEach(async ({ api }) => {
    await api.delete(`/api/queries/${queryId}`).catch(() => undefined);
  });

  /** Someone else saves the query while it is open on the page, then the page saves its own version. */
  async function saveOverTheirs(page: Page, api: RedashApi) {
    await openQuerySource(page, queryId);
    await setSql(page, "select 'mine' as v");
    await api.post(`/api/queries/${queryId}`, { query: "select 'theirs' as v" });
    await saveButton(page).click();
  }

  test.describe("when the server reports the conflict", () => {
    test.beforeEach(async ({ page, api }) => {
      // The server does not notice the conflict by itself (see the test below), so the answer to a save that
      // carries a version is given here. A save without one, which overwrites, reaches the server.
      await page.route(
        (url) => url.pathname === `/api/queries/${queryId}`,
        (route) =>
          route.request().method() === "POST" && "version" in route.request().postDataJSON()
            ? route.fulfill({ status: 409, json: { message: "Conflict" } })
            : route.continue()
      );
      await saveOverTheirs(page, api);
      await expect(confirm(page)).toContainText("the query has been modified by another user");
    });

    test("Overwrite stores the version on the page", async ({ page, api }) => {
      expect(await storedSql(api)).toBe("select 'theirs' as v");
      await confirm(page).getByRole("button", { name: "Overwrite" }).click();
      await expect(confirm(page)).toHaveCount(0);
      await expect(toast(page).filter({ hasText: "Query saved" })).toBeVisible();
      expect(await storedSql(api)).toBe("select 'mine' as v");
      await expect(saveButton(page)).not.toHaveText(/\*/);
    });

    test("Cancel keeps the other version and says that the changes are not saved", async ({ page, api }) => {
      await confirm(page).getByRole("button", { name: "Cancel" }).click();
      await expect(confirm(page)).toHaveCount(0);
      await expect(toast(page).filter({ hasText: "Changes not saved" })).toContainText(
        "Please copy/backup your changes and reload this page."
      );
      expect(await storedSql(api)).toBe("select 'theirs' as v");
      await expect(saveButton(page)).toHaveText(/Save\s*\*/);
    });
  });

  test("asks before it overwrites the other version", async ({ page, api }) => {
    knownIssue("query-overwrite-not-detected");
    await saveOverTheirs(page, api);
    await expect(confirm(page)).toBeVisible();
    expect(await storedSql(api)).toBe("select 'theirs' as v");
  });
});
