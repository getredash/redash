import type { Page } from "@playwright/test";
import { ui } from "../../support/components";
import { expect, test } from "../../support/fixtures";
import { byTest, toast } from "../../support/ui";
import {
  Created,
  counterValue,
  createDashboardViaApi,
  getDashboard,
  openDashboard,
  type SeededQuery,
  seedQueries,
  widgetByTitle,
} from "./helpers";

const dialog = (page: Page) => page.locator(ui.dialog.open).filter({ hasText: "Add to Dashboard" });
const search = (page: Page) => dialog(page).getByPlaceholder("Search a dashboard by name");
const results = (page: Page) => dialog(page).locator(ui.listItem);
const okButton = (page: Page) => dialog(page).locator(ui.dialog.ok);

test.describe("Adding a visualization to a dashboard from the query page", () => {
  const created = new Created();
  let query: SeededQuery;
  test.beforeAll(async ({ api, seed }) => {
    query = await seedQueries.byCategory(api, created, seed.dataSources.postgres);
  });
  test.afterAll(async ({ api }) => {
    await created.archiveAll(api);
  });

  async function openDialog(page: Page) {
    await page.goto(`/queries/${query.id}#${query.viz.counter}`);
    await expect(counterValue(page.locator(ui.tabs.activePane))).toBeVisible();
    await byTest(page, "QueryControlDropdownButton").click();
    await page.locator(ui.dropdown.openItem).filter({ hasText: "Add to Dashboard" }).click();
    await expect(search(page)).toBeFocused();
  }

  test("finds a dashboard by name and adds the visualization whose tab is open", async ({ page, api }) => {
    const dashboard = await createDashboardViaApi(api, created, "D Add from query");
    await openDialog(page);
    await expect(okButton(page)).toBeDisabled();
    await expect(results(page)).toHaveCount(0);

    await page.keyboard.type(dashboard.name);
    await expect(results(page)).toHaveCount(1);
    await expect(results(page)).toContainText(dashboard.name);
    await results(page).click();
    // The chosen dashboard takes the place of the search box
    await expect(search(page)).toHaveCount(0);
    await expect(results(page)).toContainText(dashboard.name);
    await okButton(page).click();

    await expect(dialog(page)).toHaveCount(0);
    await expect(toast(page)).toContainText("Widget added to dashboard");
    await expect
      .poll(async () => (await getDashboard(api, dashboard.id)).widgets.map((widget) => widget.visualization?.id))
      .toEqual([query.viz.counter]);

    // The notification links to the dashboard, which shows the widget
    await toast(page).getByRole("link", { name: dashboard.name }).click();
    await expect(page).toHaveURL(new RegExp(`/dashboards/${dashboard.id}`));
    await expect(counterValue(widgetByTitle(page, query.name))).toBeVisible();
  });

  test("a chosen dashboard can be taken back, and Cancel adds nothing", async ({ page, api }) => {
    const dashboard = await createDashboardViaApi(api, created, "D Add from query cancelled");
    await openDialog(page);
    await search(page).fill(dashboard.name);
    await results(page).filter({ hasText: dashboard.name }).click();
    await expect(okButton(page)).toBeEnabled();

    await results(page).getByRole("button").click();
    await expect(okButton(page)).toBeDisabled();
    await expect(search(page)).toHaveValue(dashboard.name);

    await results(page).filter({ hasText: dashboard.name }).click();
    await dialog(page).locator(ui.dialog.cancel).click();
    await expect(dialog(page)).toHaveCount(0);
    expect((await getDashboard(api, dashboard.id)).widgets).toEqual([]);
  });

  test("a search without a match offers nothing, and the x empties the search", async ({ page }) => {
    await openDialog(page);
    const answered = page.waitForResponse((r) => r.url().includes("/api/dashboards?") && r.url().includes("q=no-such"));
    await search(page).fill("no-such-dashboard-anywhere");
    await answered;
    await expect(results(page)).toHaveCount(0);
    await dialog(page).locator(ui.dialog.body).getByRole("button").click();
    await expect(search(page)).toHaveValue("");
    await expect(okButton(page)).toBeDisabled();
  });
});

test.describe("Expanded view of a widget", () => {
  const created = new Created();
  test.afterAll(async ({ api }) => {
    await created.archiveAll(api);
  });

  test("shows the visualization in a wide dialog with the widget's title, and closes again", async ({
    page,
    api,
    seed,
  }) => {
    const query = await seedQueries.tableRows(api, created, seed.dataSources.postgres);
    const dashboard = await createDashboardViaApi(api, created, "D Expanded widget");
    await api.post("/api/widgets", {
      dashboard_id: dashboard.id,
      visualization_id: query.viz.table,
      text: "",
      width: 1,
      options: { isHidden: false, parameterMappings: {}, position: { col: 0, row: 0, sizeX: 4, sizeY: 6 } },
    });
    await openDashboard(page, dashboard.id);
    const widget = widgetByTitle(page, query.name);
    const expand = widget.getByRole("button").filter({ has: page.locator(".zmdi-fullscreen") });
    const expanded = page.locator(ui.dialog.open).filter({ hasText: query.name });

    for (const close of ["button", "x", "Escape"]) {
      await widget.hover();
      await expand.click();
      await expect(expanded).toBeVisible();
      await expect(expanded.locator(ui.table.row)).toHaveCount(12);
      if (close === "button") {
        // "width: 95%" of the window, while the widget itself is a third of the grid
        await expect
          .poll(async () => ((await expanded.boundingBox())?.width ?? 0) / (page.viewportSize()?.width ?? 1))
          .toBeGreaterThan(0.9);
        await expanded.locator(ui.dialog.footer).getByRole("button", { name: "Close" }).click();
      } else if (close === "x") {
        await expanded.locator(ui.dialog.close).click();
      } else {
        // The dialog takes the focus, and with it the keys, once it has opened
        await expect(page.locator(":focus")).toHaveCount(1);
        await expect
          .poll(() => expanded.evaluate((d) => !!d.parentElement?.contains(document.activeElement)))
          .toBe(true);
        await page.keyboard.press("Escape");
      }
      await expect(expanded).toHaveCount(0);
      await expect(widget.locator(ui.table.row).first()).toBeVisible();
    }
  });

  test("keeps the filters chosen in the widget", async ({ page, api, seed }) => {
    const query = await seedQueries.filtersRevenue(api, created, seed.dataSources.postgres);
    const dashboard = await createDashboardViaApi(api, created, "D Expanded widget filters");
    await api.post("/api/widgets", {
      dashboard_id: dashboard.id,
      visualization_id: query.viz.table,
      text: "",
      width: 1,
      options: { isHidden: false, parameterMappings: {}, position: { col: 0, row: 0, sizeX: 6, sizeY: 10 } },
    });
    await openDashboard(page, dashboard.id);
    const widget = widgetByTitle(page, query.name);
    const filter = widget.locator(ui.select.root).first();
    await filter.locator(ui.select.trigger).click();
    await page.locator(ui.select.openOption).filter({ hasText: "Software" }).click();
    await expect(filter).toContainText("Software");

    await widget.hover();
    await widget
      .getByRole("button")
      .filter({ has: page.locator(".zmdi-fullscreen") })
      .click();
    const expanded = page.locator(ui.dialog.open).filter({ hasText: query.name });
    await expect(expanded.locator(ui.select.root).first()).toContainText("Software");
  });
});
