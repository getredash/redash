import type { BrowserContext, Page } from "@playwright/test";
import { ui } from "../../support/components";
import { ADMIN } from "../../support/env";
import { expect, test, uniqueName } from "../../support/fixtures";
import { knownIssue } from "../../support/known-issues";
import { byTest, createQueryViaApi, setSql } from "../../support/ui";

const prompt = (page: Page) => page.locator(ui.confirm.root).filter({ hasText: "Your session has expired" });

/** Logs this browser out behind the page's back. Other browsers of the same user stay logged in. */
const endSession = (context: BrowserContext) => context.clearCookies({ name: /^(session|remember_token)$/ });

test.describe("A session that ends while the application is open", () => {
  test("a prompt opens a login window; after the login the page goes on where it was", async ({ page, context }) => {
    await page.goto("/queries");
    await expect(page.locator(ui.table.row).first()).toBeVisible();
    await endSession(context);
    await page.locator(`${ui.navbar.root} a[href="alerts"]`).click();
    await expect(prompt(page)).toBeVisible();
    // Nothing on the page works without logging in, so the prompt cannot be dismissed
    await page.keyboard.press("Escape");
    await expect(prompt(page)).toBeVisible();

    const opened = page.waitForEvent("popup");
    await prompt(page).getByRole("button", { name: /Login/ }).click();
    const popup = await opened;
    const closed = popup.waitForEvent("close");
    await popup.locator('input[name="email"]').fill(ADMIN.email);
    await popup.locator('input[name="password"]').fill(ADMIN.password);
    await popup.locator('button[type="submit"]').click();

    // The window closes by itself, and the page loads what it could not load before, without being reloaded
    await closed;
    await expect(prompt(page)).toHaveCount(0);
    await expect(page).toHaveURL(/\/alerts/);
    await expect(page.getByRole("link", { name: /New Alert/ })).toBeVisible();
    expect((await page.request.get("/api/session")).ok()).toBe(true);
  });

  test("saving a query asks to log in as well", async ({ page, context, api, seed }) => {
    knownIssue("expired-session-save-fails");
    const { id } = await createQueryViaApi(api, {
      name: uniqueName("A expired session"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 1",
      run: false,
    });
    await page.goto(`/queries/${id}/source`);
    await setSql(page, "select 2");
    await endSession(context);
    await byTest(page, "SaveButton").click();
    await expect(prompt(page)).toBeVisible();
  });
});
