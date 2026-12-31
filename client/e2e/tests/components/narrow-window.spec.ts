import type { Locator, Page } from "@playwright/test";
import { ui } from "../../support/components";
import { expect, test, uniqueName } from "../../support/fixtures";
import { byTest, createQueryViaApi, selectOptions, tableRows } from "../../support/ui";

/** A phone in portrait: nothing that opens may stick out of the window, where it could not be reached. */
const WINDOW = { width: 375, height: 700 };
test.use({ viewport: WINDOW });

async function expectInsideWindow(opened: Locator) {
  await expect(opened).toHaveCount(1);
  // It may still be growing or sliding into its place
  await expect(async () => {
    const box = await opened.boundingBox();
    expect(box?.width, "width").toBeGreaterThan(0);
    expect(box?.x, "left edge").toBeGreaterThanOrEqual(0);
    expect((box?.x ?? 0) + (box?.width ?? 0), "right edge").toBeLessThanOrEqual(WINDOW.width);
    expect(box?.y, "top edge").toBeGreaterThanOrEqual(0);
    expect((box?.y ?? 0) + (box?.height ?? 0), "bottom edge").toBeLessThanOrEqual(WINDOW.height);
  }).toPass({ timeout: 10_000 });
}

const parameter = (page: Page, name: string) => byTest(page, `ParameterName-${name}`);

test.describe("On a narrow window", () => {
  let queryId: number;
  test.beforeAll(async ({ api, seed }) => {
    const common = { global: false };
    const query = await createQueryViaApi(api, {
      name: uniqueName("C narrow window"),
      dataSourceId: seed.dataSources.postgres,
      // Brackets keep the result table from formatting the value as a date
      sql: "select '{{ size }}' as size, '[{{ day }}]' as day",
      options: {
        parameters: [
          { ...common, name: "size", title: "size", type: "enum", enumOptions: "small\nmedium\nlarge", value: "small" },
          { ...common, name: "day", title: "day", type: "date", value: "2026-06-02" },
        ],
      },
    });
    queryId = query.id;
  });
  test.afterAll(async ({ api }) => {
    await api.delete(`/api/queries/${queryId}`).catch(() => undefined);
  });

  test("a select and a date picker open inside the window, and their values are applied", async ({ page }) => {
    await page.goto(`/queries/${queryId}`);
    await expect.poll(() => tableRows(page)).toEqual([expect.arrayContaining(["small", "[2026-06-02]"])]);

    await parameter(page, "size").locator(ui.select.trigger).click();
    await expectInsideWindow(page.locator(ui.select.openList));
    await selectOptions(page).filter({ hasText: "medium" }).click();
    await expect(parameter(page, "size")).toContainText("medium");

    await parameter(page, "day").locator("input").first().click();
    await expectInsideWindow(page.locator(ui.datePicker.openPopup));
    await page
      .locator(`${ui.datePicker.openPopup} ${ui.datePicker.cellInner}`)
      .getByText("17", { exact: true })
      .click();
    await expect(page.locator(ui.datePicker.openPopup)).toHaveCount(0);

    await byTest(page, "ParameterApplyButton").getByRole("button").click();
    await expect.poll(() => tableRows(page)).toEqual([expect.arrayContaining(["medium", "[2026-06-17]"])]);
  });

  test("a menu opens inside the window", async ({ page }) => {
    await page.goto(`/queries/${queryId}`);
    await byTest(page, "QueryPageHeaderMoreButton").click();
    await expectInsideWindow(page.locator(ui.dropdown.open));
    await expect(page.locator(ui.dropdown.openItem).filter({ hasText: "Archive" })).toBeVisible();
  });

  test("a dialog fits into the window, and its buttons can be reached", async ({ page }) => {
    await page.goto("/data_sources");
    await expect(byTest(page, "CardsList")).toBeVisible();
    await byTest(page, "CreateDataSourceButton").click();
    const dialog = page.locator(ui.dialog.open);
    await expectInsideWindow(dialog);
    await byTest(page, "CreateSourceCancelButton").click();
    await expect(dialog).toHaveCount(0);
  });
});
