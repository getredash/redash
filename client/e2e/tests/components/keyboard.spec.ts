import type { Page } from "@playwright/test";
import { focusFirstMenuItem, ui } from "../../support/components";
import { DATA_SOURCES } from "../../support/env";
import { expect, test, uniqueName } from "../../support/fixtures";
import { byTest, createQueryViaApi } from "../../support/ui";

/** Whether the focus is on the element matching the selector, or on something inside it. */
const hasFocus = (page: Page, selector: string) =>
  page.evaluate((sel) => !!document.activeElement?.closest(sel), selector);

test.describe("Keyboard: selects", () => {
  const select = (page: Page) => byTest(page, "SelectDataSource");
  const options = (page: Page) => page.locator(ui.select.openOption);
  const highlighted = (page: Page) => page.locator(ui.select.highlightedOption);

  test.beforeEach(async ({ page }) => {
    await page.goto("/queries/new");
    await expect(select(page)).toBeVisible();
    // Start from a known value: the page remembers the last data source
    await select(page).locator(ui.select.trigger).click();
    await options(page).filter({ hasText: DATA_SOURCES.csv }).click();
    await expect(select(page)).toContainText(DATA_SOURCES.csv);
    await expect(options(page)).toHaveCount(0);
    await select(page).locator(ui.select.searchInput).focus();
  });

  test("ArrowDown opens the list, the arrows move through it and Enter chooses", async ({ page }) => {
    await page.keyboard.press("ArrowDown");
    // The list opens on the chosen option
    await expect(highlighted(page)).toHaveText(DATA_SOURCES.csv);
    const names = (await options(page).allInnerTexts()).map((name) => name.trim());
    const start = names.indexOf(DATA_SOURCES.csv);

    await page.keyboard.press("ArrowDown");
    await expect(highlighted(page)).toHaveText(names[start + 1]);
    await page.keyboard.press("ArrowDown");
    await expect(highlighted(page)).toHaveText(names[start + 2]);
    await page.keyboard.press("ArrowUp");
    await expect(highlighted(page)).toHaveText(names[start + 1]);
    // Nothing is chosen until Enter
    await expect(select(page)).toContainText(DATA_SOURCES.csv);
    await page.keyboard.press("Enter");
    await expect(select(page)).toContainText(names[start + 1]);
    await expect(options(page)).toHaveCount(0);
    expect(await hasFocus(page, '[data-test="SelectDataSource"]')).toBe(true);
  });

  test("Escape closes the list and keeps the value and the focus", async ({ page }) => {
    await page.keyboard.press("Enter");
    await expect(options(page).first()).toBeVisible();
    await page.keyboard.press("ArrowDown");
    await expect(highlighted(page)).not.toHaveText(DATA_SOURCES.csv);
    await page.keyboard.press("Escape");
    await expect(options(page)).toHaveCount(0);
    await expect(select(page)).toContainText(DATA_SOURCES.csv);
    expect(await hasFocus(page, '[data-test="SelectDataSource"]')).toBe(true);
  });

  test("typing filters the list and Enter chooses the match; Tab moves on", async ({ page }) => {
    await page.keyboard.type("e2e postgres");
    await expect(options(page)).toHaveCount(1);
    await expect(highlighted(page)).toHaveText(DATA_SOURCES.postgres);
    await page.keyboard.press("Enter");
    await expect(select(page)).toContainText(DATA_SOURCES.postgres);
    await page.keyboard.press("Tab");
    expect(await hasFocus(page, '[data-test="SelectDataSource"]')).toBe(false);
    await expect(options(page)).toHaveCount(0);
  });
});

test.describe("Keyboard: menus", () => {
  let queryId: number;
  test.beforeAll(async ({ api, seed }) => {
    const query = await createQueryViaApi(api, {
      name: uniqueName("C keyboard menu"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 1",
      run: false,
    });
    queryId = query.id;
  });
  test.afterAll(async ({ api }) => {
    await api.delete(`/api/queries/${queryId}`).catch(() => undefined);
  });

  const items = (page: Page) => page.locator(ui.dropdown.openItem);
  const active = (page: Page) => page.locator(ui.dropdown.activeItem);

  test.beforeEach(async ({ page }) => {
    await page.goto(`/queries/${queryId}/source`);
    await byTest(page, "QueryPageHeaderMoreButton").focus();
    await page.keyboard.press("Enter");
    await expect(items(page).first()).toBeVisible();
    await focusFirstMenuItem(page);
  });

  test("Enter opens the menu, the arrows move through it, Escape closes it and returns to the button", async ({
    page,
  }) => {
    await expect(active(page)).toContainText("Fork");
    await page.keyboard.press("ArrowDown");
    await expect(active(page)).toHaveText("Archive");
    await page.keyboard.press("ArrowUp");
    await expect(active(page)).toContainText("Fork");
    await page.keyboard.press("Escape");
    await expect(items(page)).toHaveCount(0);
    expect(await hasFocus(page, '[data-test="QueryPageHeaderMoreButton"]')).toBe(true);
  });

  test("Enter on an item does what a click does", async ({ page }) => {
    await page.keyboard.press("ArrowDown");
    await expect(active(page)).toHaveText("Archive");
    await page.keyboard.press("Enter");
    await expect(page.locator(ui.confirm.root)).toContainText("Archive Query");
  });
});

test.describe("Keyboard: dialogs", () => {
  test("the focus goes into the dialog, stays in it, and Escape closes it", async ({ page }) => {
    await page.goto("/data_sources");
    await expect(byTest(page, "CardsList")).toBeVisible();
    await byTest(page, "CreateDataSourceButton").focus();
    await page.keyboard.press("Enter");
    const dialog = page.locator(ui.dialog.open);
    await expect(byTest(dialog, "SearchSource")).toBeFocused();

    // Once around: through everything in the dialog and back to the search box, never behind it
    const inDialog = () =>
      page.evaluate((root) => {
        const focused = document.activeElement;
        return !!focused && Array.from(document.querySelectorAll(root)).some((d) => d.parentElement?.contains(focused));
      }, ui.dialog.root);
    let tabs = 0;
    do {
      await page.keyboard.press("Tab");
      tabs += 1;
      expect(await inDialog(), `the focus is in the dialog after ${tabs} times Tab`).toBe(true);
    } while (tabs < 15 && !(await hasFocus(page, '[data-test="SearchSource"]')));
    await expect(byTest(dialog, "SearchSource")).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    expect(await inDialog()).toBe(true);
    await expect(byTest(dialog, "SearchSource")).not.toBeFocused();

    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
  });

  test("a dialog with a form is submitted with Enter", async ({ page, api }) => {
    const name = uniqueName("C keyboard group");
    await page.goto("/groups");
    await page.getByRole("button", { name: /New Group/ }).click();
    const dialog = page.locator(ui.dialog.open);
    await expect(dialog.locator("input")).toBeFocused();
    await page.keyboard.type(name);
    await page.keyboard.press("Enter");
    await page.waitForURL(/\/groups\/\d+/);
    await expect(page.locator("body")).toContainText(name);
    await api.delete(`/api/groups/${page.url().match(/\/groups\/(\d+)/)?.[1]}`);
  });
});
