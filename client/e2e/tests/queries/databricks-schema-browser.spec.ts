import type { Page } from "@playwright/test";
import { ui } from "../../support/components";
import { INTERNAL } from "../../support/env";
import { expect, test, uniqueName } from "../../support/fixtures";
import { createQueryViaApi, getSql } from "../../support/ui";
import { openQuerySource, schemaColumns, schemaTables, texts } from "./helpers";

/**
 * The schema browser of Databricks data sources, with its list of databases. There is no Databricks to talk to, so
 * the page is told that a PostgreSQL data source is a Databricks one and the schema requests are answered here.
 */
const DATABASES: Record<string, Record<string, string[]>> = {
  default: { events: ["id", "happened_at"], visits: ["url"] },
  sales: { invoices: ["number", "total"], customers: ["name"] },
  staging: {},
};

const browser = (page: Page) => page.locator(".databricks-schema-browser");
const databaseSelect = (page: Page) => browser(page).locator(ui.select.root);
const filterInput = (page: Page) => browser(page).getByPlaceholder("Filter tables & columns...");

test.describe("Databricks schema browser", () => {
  let dataSourceId: number;
  let queryId: number;
  test.beforeAll(async ({ api }) => {
    const { host, port, user, password, db } = INTERNAL.postgres;
    const name = uniqueName("Q Databricks");
    const options = { host, port, user, password, dbname: db };
    dataSourceId = (await api.post("/api/data_sources", { name, type: "pg", options })).id;
    const query = await createQueryViaApi(api, { name, dataSourceId, sql: "select ", run: false });
    queryId = query.id;
  });
  test.afterAll(async ({ api }) => {
    await api.delete(`/api/queries/${queryId}`).catch(() => undefined);
    await api.delete(`/api/data_sources/${dataSourceId}`).catch(() => undefined);
  });

  /** Opens the query with the requests answered as above; returns the schema requests the page has made. */
  async function open(page: Page): Promise<string[]> {
    const requested: string[] = [];
    await page.route(
      (url) => url.pathname === "/api/data_sources",
      async (route) => {
        const response = await route.fetch();
        const sources = (await response.json()) as { id: number; type: string }[];
        const json = sources.map((source) => (source.id === dataSourceId ? { ...source, type: "databricks" } : source));
        await route.fulfill({ response, json });
      }
    );
    await page.route(
      (url) => url.pathname.startsWith(`/api/databricks/databases/${dataSourceId}`),
      (route) => {
        const url = new URL(route.request().url());
        const [database, kind, table] = url.pathname.split("/").slice(5);
        requested.push([database || "databases", kind, table, url.search].filter(Boolean).join(" "));
        if (!database) {
          return route.fulfill({ json: Object.keys(DATABASES) });
        }
        const column = (name: string) => ({ name, type: "STRING" });
        if (kind === "columns") {
          return route.fulfill({ json: DATABASES[database][table].map(column) });
        }
        const schema = Object.entries(DATABASES[database]).map(([name, columns]) => ({
          name: `${database}.${name}`,
          columns: columns.map(column),
        }));
        return route.fulfill({ json: { schema, has_columns: true } });
      }
    );
    await openQuerySource(page, queryId);
    return requested;
  }

  test("lists the tables of the default database, and of another one once it is chosen", async ({ page }) => {
    await open(page);
    await expect(databaseSelect(page)).toContainText("default");
    await expect.poll(() => texts(schemaTables(page))).toEqual(["events", "visits"]);

    // The columns show when the table is opened, and a column is put into the query with a click
    await schemaTables(page).filter({ hasText: "events" }).click();
    await expect.poll(() => texts(schemaColumns(page))).toEqual(["id STRING", "happened_at STRING"]);
    await schemaColumns(page).filter({ hasText: "happened_at" }).click();
    await expect.poll(() => getSql(page)).toContain("happened_at");

    await databaseSelect(page).locator(ui.select.trigger).click();
    await expect.poll(() => texts(page.locator(ui.select.openOption))).toEqual(["default", "sales", "staging"]);
    await page.locator(ui.select.openOption).filter({ hasText: "sales" }).click();
    await expect(databaseSelect(page)).toContainText("sales");
    await expect.poll(() => texts(schemaTables(page))).toEqual(["invoices", "customers"]);
    await expect(schemaColumns(page)).toHaveCount(0);

    // The page opens on the last chosen database
    await page.reload();
    await expect(databaseSelect(page)).toContainText("sales");
    await expect.poll(() => texts(schemaTables(page))).toEqual(["invoices", "customers"]);
  });

  test("the list of databases and the tables can be filtered by typing", async ({ page }) => {
    await open(page);
    await expect(schemaTables(page)).toHaveCount(2);
    await databaseSelect(page).locator(ui.select.trigger).click();
    await page.keyboard.type("SAL");
    await expect.poll(() => texts(page.locator(ui.select.openOption))).toEqual(["sales"]);
    await page.keyboard.press("Enter");
    await expect.poll(() => texts(schemaTables(page))).toEqual(["invoices", "customers"]);

    await filterInput(page).fill("inv");
    await expect.poll(() => texts(schemaTables(page))).toEqual(["invoices"]);
    await filterInput(page).fill("");
    await expect(schemaTables(page)).toHaveCount(2);
  });

  test("the refresh button loads the databases and the tables again", async ({ page }) => {
    const requested = await open(page);
    await expect(schemaTables(page)).toHaveCount(2);
    requested.length = 0;
    await browser(page).locator(".load-button").getByRole("button").click();
    await expect.poll(() => [...requested].sort()).toEqual(["databases ?refresh=true", "default tables ?refresh=true"]);
    await expect(schemaTables(page)).toHaveCount(2);
  });
});
