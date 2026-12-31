import type { Locator, Page } from "@playwright/test";
import { ui } from "../../support/components";
import { expect, test, uniqueName } from "../../support/fixtures";
import { byTest, dismissToasts, toast } from "../../support/ui";

const CERTIFICATE = "-----BEGIN CERTIFICATE-----\nnot a real one\n-----END CERTIFICATE-----\n";
const base64 = (text: string) => Buffer.from(text).toString("base64");

const field = (scope: Locator, label: string) =>
  scope.locator(ui.form.field).filter({ has: scope.page().getByText(label, { exact: true }) });

/** Clicks the upload button of a field and chooses a file in the browser's file dialog. */
async function upload(page: Page, button: Locator, name: string, content: string) {
  const chooser = page.waitForEvent("filechooser");
  await button.click();
  await (await chooser).setFiles({ name, mimeType: "application/x-pem-file", buffer: Buffer.from(content) });
}

test.describe("File fields of a data source", () => {
  const created: number[] = [];
  test.afterAll(async ({ api }) => {
    for (const id of created) {
      await api.delete(`/api/data_sources/${id}`).catch(() => undefined);
    }
  });

  test("a chosen file can be removed and replaced, and its content is saved with the form", async ({ page, api }) => {
    const name = uniqueName("DS file field");
    await page.goto("/data_sources");
    await expect(byTest(page, "CardsList")).toBeVisible();
    await page.getByRole("button", { name: /New Data Source/ }).click();
    await byTest(page, "SearchSource").fill("prometheus");
    const dialog = byTest(page, "CreateSourceDialog");
    await dialog.locator('[data-test="PreviewItem"][data-test-type="prometheus"]').click();
    await byTest(dialog, "Name").fill(name);
    await byTest(dialog, "Prometheus API URL").fill("http://prometheus.example.com");

    // The certificates are among the settings that are folded away
    await dialog.getByRole("button", { name: "Additional Settings" }).click();
    const certificate = field(dialog, "SSL Root Certificate");
    const button = certificate.locator("button").filter({ hasText: "Click to upload" });
    await expect(button).toBeEnabled();

    await upload(page, button, "wrong.pem", "the wrong file");
    await expect(certificate).toContainText("wrong.pem");
    // One file per field: the button is off while there is one
    await expect(button).toBeDisabled();
    await certificate.getByTitle("Remove file").click();
    await expect(certificate).not.toContainText("wrong.pem");
    await expect(button).toBeEnabled();
    await upload(page, button, "root.pem", CERTIFICATE);
    await expect(certificate).toContainText("root.pem");

    const request = page.waitForRequest((r) => r.url().endsWith("/api/data_sources") && r.method() === "POST");
    await byTest(page, "CreateSourceSaveButton").click();
    expect((await request).postDataJSON().options.ca_cert_File).toBe(base64(CERTIFICATE));
    await page.waitForURL(/\/data_sources\/\d+$/);
    const id = Number(page.url().match(/\/data_sources\/(\d+)/)?.[1]);
    created.push(id);
    await expect(toast(page)).toContainText("Saved.");
    await dismissToasts(page);

    // Like a password, the file is not sent back to the browser: the server answers with a placeholder
    expect((await api.get(`/api/data_sources/${id}`)).options.ca_cert_File).toBe("--------");

    // Saving something else leaves the stored file as it is
    await byTest(page, "Name").fill(`${name} renamed`);
    const update = page.waitForRequest((r) => r.url().endsWith(`/api/data_sources/${id}`) && r.method() === "POST");
    await page.getByRole("button", { name: "Save" }).click();
    expect((await update).postDataJSON().options.ca_cert_File).toBe("--------");
    await expect(toast(page)).toContainText("Saved.");
    expect((await api.get(`/api/data_sources/${id}`)).options.ca_cert_File).toBe("--------");
  });
});
