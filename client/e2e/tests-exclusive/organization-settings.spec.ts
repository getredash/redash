import type { Page } from "@playwright/test";
import { ui } from "../support/components";
import { VIEWER } from "../support/env";
import { expect, test, uniqueName } from "../support/fixtures";
import { byTest, createQueryViaApi, createVisualizationViaApi, dismissToasts, toast } from "../support/ui";

/**
 * Settings of the whole organization that other tests depend on: with public URLs disabled every sharing and
 * embedding test fails, and the thousands separator changes every formatted number. So these tests are in a
 * project of their own that runs alone, after the other tests have finished (see playwright.config.ts).
 */
test.describe.configure({ mode: "serial" });

const table = (page: Page) => byTest(page, "TableVisualization");

test.describe("Disable public URLs", () => {
  test.afterEach(async ({ api }) => {
    await api.post("/api/settings/organization", { disable_public_urls: false });
  });

  test("a shared dashboard cannot be shared any more and its public address stops working", async ({
    page,
    anonPage,
    api,
    seed,
  }) => {
    const query = await createQueryViaApi(api, {
      name: uniqueName("X public urls dashboard query"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 'visible to the public' as message",
    });
    const tableId = (await api.get(`/api/queries/${query.id}`)).visualizations[0].id;
    const dashboard = await api.post("/api/dashboards", { name: uniqueName("X public urls dashboard") });
    await api.post("/api/widgets", {
      dashboard_id: dashboard.id,
      visualization_id: tableId,
      text: "",
      width: 1,
      options: { isHidden: false, parameterMappings: {}, position: { col: 0, row: 0, sizeX: 6, sizeY: 6 } },
    });
    await api.post(`/api/dashboards/${dashboard.id}`, { is_draft: false });
    const { public_url: publicUrl } = await api.post(`/api/dashboards/${dashboard.id}/share`);
    const publicPath = new URL(publicUrl).pathname;

    try {
      await page.goto(`/dashboards/${dashboard.id}`);
      await expect(byTest(page, "OpenShareForm")).toBeVisible();
      await anonPage.goto(publicPath);
      await expect(table(anonPage)).toContainText("visible to the public");

      await api.post("/api/settings/organization", { disable_public_urls: true });

      await page.reload();
      await expect(byTest(page, "DashboardMoreButton")).toBeVisible();
      await expect(table(page)).toContainText("visible to the public");
      await expect(byTest(page, "OpenShareForm")).toHaveCount(0);

      // The page loads and renders none of the content
      await anonPage.goto(publicPath, { waitUntil: "networkidle" });
      await expect(table(anonPage)).toHaveCount(0);
      await expect(anonPage.getByText("visible to the public")).toHaveCount(0);

      // Enabled again, the same address works again
      await api.post("/api/settings/organization", { disable_public_urls: false });
      await anonPage.goto(publicPath);
      await expect(table(anonPage)).toContainText("visible to the public");
    } finally {
      await api.delete(`/api/dashboards/${dashboard.id}`).catch(() => undefined);
      await api.delete(`/api/queries/${query.id}`).catch(() => undefined);
    }
  });

  test("a query offers neither the embed dialog nor its API key, and its embed address stops working", async ({
    page,
    anonPage,
    api,
    seed,
  }) => {
    const query = await createQueryViaApi(api, {
      name: uniqueName("X public urls embed query"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 'embedded for the public' as message",
    });
    const tableId = (await api.get(`/api/queries/${query.id}`)).visualizations[0].id;
    const embedPath = `/embed/query/${query.id}/visualization/${tableId}?api_key=${query.api_key}`;
    const openMenu = page.locator(ui.dropdown.open);

    try {
      await page.goto(`/queries/${query.id}/source`);
      await expect(table(page)).toContainText("embedded for the public");
      await byTest(page, "QueryControlDropdownButton").click();
      await expect(byTest(page, "ShowEmbedDialogButton")).toBeVisible();
      await page.keyboard.press("Escape");
      await byTest(page, "QueryPageHeaderMoreButton").click();
      await expect(openMenu.getByText("Show API Key")).toBeVisible();
      await anonPage.goto(embedPath);
      await expect(table(anonPage)).toContainText("embedded for the public");

      await api.post("/api/settings/organization", { disable_public_urls: true });

      await page.reload();
      await expect(table(page)).toContainText("embedded for the public");
      await byTest(page, "QueryPageHeaderMoreButton").click();
      await expect(openMenu.locator(ui.dropdown.item).first()).toBeVisible();
      await expect(openMenu.getByText("Show API Key")).toHaveCount(0);
      await page.keyboard.press("Escape");
      await byTest(page, "QueryControlDropdownButton").click();
      await expect(openMenu.locator(ui.dropdown.item).first()).toBeVisible();
      await expect(byTest(page, "ShowEmbedDialogButton")).toHaveCount(0);

      // The page loads and renders none of the content
      await anonPage.goto(embedPath, { waitUntil: "networkidle" });
      await expect(table(anonPage)).toHaveCount(0);
      await expect(anonPage.getByText("embedded for the public")).toHaveCount(0);
    } finally {
      await api.delete(`/api/queries/${query.id}`).catch(() => undefined);
    }
  });
});

test.describe("Number format", () => {
  test("a thousands separator typed in the settings is saved and groups the integers of a result", async ({
    page,
    api,
    seed,
  }) => {
    const settings = async () => (await api.get("/api/settings/organization")).settings;
    const before = await settings();
    const query = await createQueryViaApi(api, {
      name: uniqueName("X thousands separator query"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 1234567 as n",
    });
    // A counter formats its number itself and must not follow the setting for tables
    const counterId = await createVisualizationViaApi(api, query.id, {
      type: "COUNTER",
      name: "X counter",
      options: { counterColName: "n", rowNumber: 1, stringThousandSeparator: "," },
    });

    try {
      await page.goto("/settings/general");
      const input = byTest(page, "ThousandsSeparatorInput");
      await expect(input).toBeVisible();
      await input.fill(" ");
      await byTest(page, "OrganizationSettingsSaveButton").click();
      await expect(toast(page)).toContainText("Settings changes saved.");
      await dismissToasts(page);

      await page.reload();
      await expect(byTest(page, "ThousandsSeparatorInput")).toHaveValue(" ");

      await page.goto(`/queries/${query.id}`);
      await expect(table(page).locator(`${ui.table.row} td`).first()).toHaveText("1 234 567");
      await page.goto(`/queries/${query.id}#${counterId}`);
      await expect(page.locator(".counter-visualization-value")).toHaveText("1,234,567");
    } finally {
      await api.post("/api/settings/organization", { thousands_separator: before.thousands_separator });
      await api.delete(`/api/queries/${query.id}`).catch(() => undefined);
    }
    expect((await settings()).thousands_separator).toBe(before.thousands_separator);

    await page.goto(`/queries/${query.id}`);
    await expect(page.getByText("1 234 567")).toHaveCount(0);
  });
});

test.describe("Manage permissions", () => {
  test.afterEach(async ({ api }) => {
    await api.post("/api/settings/organization", { feature_show_permissions_control: false });
  });

  test("the menu entry comes with the setting; a user gets and loses the right to edit in its dialog", async ({
    page,
    viewerPage,
    api,
    seed,
  }) => {
    const query = await createQueryViaApi(api, {
      name: uniqueName("X permissions query"),
      dataSourceId: seed.dataSources.postgres,
      sql: "select 1",
    });
    const dashboard = await api.post("/api/dashboards", { name: uniqueName("X permissions dashboard") });
    await api.post(`/api/dashboards/${dashboard.id}`, { is_draft: false });
    const menuItem = page.locator(ui.dropdown.openItem).filter({ hasText: "Manage Permissions" });
    const dialog = page.locator(ui.dialog.open).filter({ hasText: "Manage Permissions" });
    const users = dialog.locator(ui.listItem);
    const viewer = users.filter({ hasText: VIEWER.name });

    try {
      await page.goto(`/queries/${query.id}/source`);
      await byTest(page, "QueryPageHeaderMoreButton").click();
      await expect(page.locator(ui.dropdown.openItem).first()).toBeVisible();
      await expect(menuItem).toHaveCount(0);

      await page.goto("/settings/general");
      await page.locator('input[name="feature_show_permissions_control"]').check();
      await byTest(page, "OrganizationSettingsSaveButton").click();
      await expect(toast(page)).toContainText("Settings changes saved.");

      for (const [path, more, object] of [
        [`/queries/${query.id}/source`, "QueryPageHeaderMoreButton", `queries/${query.id}`],
        [`/dashboards/${dashboard.id}`, "DashboardMoreButton", `dashboards/${dashboard.id}`],
      ]) {
        const canEdit = async () => (await (await viewerPage.request.get(`/api/${object}`)).json()).can_edit;
        await page.goto(path);
        await byTest(page, more).click();
        await menuItem.click();
        await expect(users).toHaveCount(1);
        await expect(users).toContainText("Author");
        expect(await canEdit()).toBe(false);

        // The list of users is searched on the server while typing
        await dialog.locator(ui.select.trigger).click();
        await page.keyboard.type(VIEWER.name);
        const options = page.locator(ui.select.openOption);
        await expect(options).toHaveCount(1);
        await options.filter({ hasText: VIEWER.name }).click();
        await expect(viewer).toHaveCount(1);
        await expect.poll(canEdit).toBe(true);

        // Whoever is in the list already is not offered again
        await dialog.locator(ui.select.trigger).click();
        await page.keyboard.type(VIEWER.name);
        await expect(options).toHaveCount(0);
        await dialog.locator(ui.dialog.title).click();

        await viewer.getByRole("button", { name: "Remove permissions" }).click();
        await expect(viewer).toHaveCount(0);
        await expect.poll(canEdit).toBe(false);
        await dialog.locator(ui.dialog.footer).getByRole("button", { name: "Close" }).click();
        await expect(dialog).toHaveCount(0);
      }
    } finally {
      await api.delete(`/api/dashboards/${dashboard.id}`).catch(() => undefined);
      await api.delete(`/api/queries/${query.id}`).catch(() => undefined);
    }
  });
});

test.describe("SAML settings", () => {
  test("each type of SAML has its own fields; the saved ones come back, and the login page offers SAML", async ({
    page,
    anonPage,
    api,
  }) => {
    const settings = async () => (await api.get("/api/settings/organization")).settings;
    const names = [
      "auth_saml_type",
      "auth_saml_sso_url",
      "auth_saml_entity_id",
      "auth_saml_x509_cert",
      "auth_saml_metadata_url",
      "auth_saml_nameid_format",
    ];
    const before = await settings();
    expect(before.auth_saml_enabled).toBe(false);
    const field = (label: string) => page.locator(ui.form.field).filter({ hasText: label }).locator("input");
    const save = async () => {
      await byTest(page, "OrganizationSettingsSaveButton").click();
      await expect(toast(page)).toContainText("Settings changes saved.");
      await dismissToasts(page);
    };
    const loginLink = anonPage.getByRole("link", { name: "SAML Login" });

    try {
      await page.goto("/settings/general");
      await expect(page.getByRole("radio", { name: "Disabled" })).toBeChecked();
      await expect(field("SAML Entity ID")).toHaveCount(0);

      await page.getByRole("radio", { name: "Enabled (Static)" }).check();
      await expect(field("SAML Metadata URL")).toHaveCount(0);
      await field("SAML Single Sign-on URL").fill("https://sso.example.com/login");
      await field("SAML Entity ID").fill("https://sso.example.com");
      await field("SAML x509 cert").fill("not a real certificate");
      await save();
      expect(await settings()).toMatchObject({
        auth_saml_enabled: true,
        auth_saml_type: "static",
        auth_saml_sso_url: "https://sso.example.com/login",
        auth_saml_entity_id: "https://sso.example.com",
        auth_saml_x509_cert: "not a real certificate",
      });
      await anonPage.goto("/login");
      await expect(loginLink).toBeVisible();

      await page.reload();
      await expect(page.getByRole("radio", { name: "Enabled (Static)" })).toBeChecked();
      await expect(field("SAML Single Sign-on URL")).toHaveValue("https://sso.example.com/login");

      await page.getByRole("radio", { name: "Enabled (Dynamic)" }).check();
      await expect(field("SAML Single Sign-on URL")).toHaveCount(0);
      // The entity id is a setting of both types
      await expect(field("SAML Entity ID")).toHaveValue("https://sso.example.com");
      await field("SAML Metadata URL").fill("https://sso.example.com/metadata");
      await field("SAML NameID Format").fill("emailAddress");
      await save();
      expect(await settings()).toMatchObject({
        auth_saml_type: "dynamic",
        auth_saml_metadata_url: "https://sso.example.com/metadata",
        auth_saml_nameid_format: "emailAddress",
      });

      await page.getByRole("radio", { name: "Disabled" }).check();
      await expect(field("SAML Metadata URL")).toHaveCount(0);
      await save();
      expect((await settings()).auth_saml_enabled).toBe(false);
      await anonPage.goto("/login");
      await expect(anonPage.locator('input[name="password"]')).toBeVisible();
      await expect(loginLink).toHaveCount(0);
    } finally {
      const values = Object.fromEntries(names.map((name) => [name, before[name]]));
      await api.post("/api/settings/organization", { ...values, auth_saml_enabled: false });
    }
  });
});
