import type { Page } from "@playwright/test";
import { ui } from "../../support/components";
import { expect, test } from "../../support/fixtures";
import { toast } from "../../support/ui";

/** Opens the home page as if the server had sent these messages with the session. */
async function openHome(page: Page, messages: string[]) {
  await page.route(
    (url) => url.pathname === "/api/session",
    async (route) => {
      const response = await route.fetch();
      await route.fulfill({ response, json: { ...(await response.json()), messages } });
    }
  );
  await page.goto("/");
  await expect(page.locator(".home-page")).toBeVisible();
}

test.describe("Warnings on the home page", () => {
  test("an unverified email address: says so, and offers to send the email again", async ({ page }) => {
    await openHome(page, ["email-not-verified"]);
    const warning = page.locator(`.home-page ${ui.alert}`);
    await expect(warning).toHaveCount(1);
    await expect(warning).toContainText("We have sent an email with a confirmation link to your email address.");

    const requested = page.waitForResponse((r) => r.url().endsWith("/verification_email/"));
    await warning.getByRole("button", { name: "Resend email" }).click();
    expect((await requested).ok()).toBe(true);
    await expect(toast(page)).toContainText("Please check your email inbox in order to verify your email address.");
  });

  test("the deprecated setting for parameters in embeds: says so, with a link", async ({ page }) => {
    await openHome(page, ["using-deprecated-embed-feature"]);
    const warning = page.locator(`.home-page ${ui.alert}`);
    await expect(warning).toHaveCount(1);
    await expect(warning).toContainText("You have enabled ALLOW_PARAMETERS_IN_EMBEDS.");
    await expect(warning.getByRole("link", { name: "Read more" })).toHaveAttribute("target", "_blank");
  });

  test("no warning without a message", async ({ page }) => {
    await openHome(page, []);
    await expect(page.locator(".home-page .container")).not.toBeEmpty();
    await expect(page.locator(`.home-page ${ui.alert}`)).toHaveCount(0);
  });
});
