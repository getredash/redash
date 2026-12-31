import type { Locator, Page } from "@playwright/test";
import { ui } from "../../support/components";
import { expect, test, uniqueName } from "../../support/fixtures";
import { createVisualizationViaApi } from "../../support/ui";
import {
  editor,
  editorTab,
  editVisualization,
  openSourcePage,
  openViewPage,
  overtype,
  preview,
  savedVisualization,
  saveVisualization,
  seedQuery,
  visualizationTab,
  clickVisualizationTab,
  SLOW_INSTANCE_TIMEOUT,
} from "./helpers";

test.describe.configure({ timeout: SLOW_INSTANCE_TIMEOUT });

const map = (scope: Page | Locator) => scope.locator(".map-visualization-container").first();

/** Width of Germany in pixels (France, with its overseas parts, is wider), which tells how far the map is zoomed in. */
const germanyWidth = (scope: Page | Locator) =>
  map(scope)
    .locator('path.leaflet-interactive:not([fill="#dddddd"])')
    .evaluateAll((paths) => Math.min(...paths.map((path) => path.getBoundingClientRect().width)));

test("the edges of the map can be typed in the Bounds tab, and the saved map opens on them", async ({
  page,
  api,
  seed,
}) => {
  const queryId = await seedQuery(
    api,
    seed.dataSources.postgres,
    uniqueName("V choropleth bounds"),
    "select 'FR' as country_code, 10 as value union all select 'DE', 20"
  );
  const id = await createVisualizationViaApi(api, queryId, {
    type: "CHOROPLETH",
    name: "V bounds",
    options: { mapType: "countries", keyColumn: "country_code", targetField: "iso_a2", valueColumn: "value" },
  });
  try {
    await openSourcePage(page, queryId);
    await expect(visualizationTab(page, id)).toBeVisible();
    await clickVisualizationTab(page, id);
    await editVisualization(page);
    await editorTab(page, "Bounds");
    const inputs = editor(page).locator(`${ui.tabs.activePane} ${ui.input.number} input`);
    await expect(inputs).toHaveCount(4);
    await expect(inputs.first()).toBeEnabled();
    await expect(map(preview(page)).locator("path.leaflet-interactive").first()).toBeVisible();
    const world = await germanyWidth(preview(page));

    // North-east latitude and longitude, then south-west: about the size of France and Germany
    const edges = [55, 16, 42, -5];
    for (const [index, value] of edges.entries()) {
      await overtype(inputs.nth(index), String(value));
      await expect(inputs.nth(index)).toHaveValue(String(value));
    }
    await expect.poll(() => germanyWidth(preview(page))).toBeGreaterThan(world * 3);

    const saved = await saveVisualization(page);
    const [[south, west], [north, east]] = (await savedVisualization(api, queryId, saved.id)).options.bounds;
    expect([north, east, south, west]).toEqual(edges);

    await openViewPage(page, queryId, id);
    await expect.poll(() => germanyWidth(page)).toBeGreaterThan(world * 3);
  } finally {
    await api.delete(`/api/queries/${queryId}`).catch(() => undefined);
  }
});
