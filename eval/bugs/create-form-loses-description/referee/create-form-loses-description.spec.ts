import { expect, test } from "../fixtures";

// Hidden referee test (Cuttlefish evaluation). The test clock is 2026-06-01T12:00:00Z.

test("a refused new event keeps every field that was typed", async ({ page }) => {
  await page.goto("/cuttlefish/preview-login");
  await page.goto("/events/new");

  await page.getByLabel("Title").fill("Pottery Class");
  await page.getByLabel("Description").fill("Make a mug to take home.");
  await page.getByLabel("Location").fill("Art Room");
  await page.getByLabel("Starts (UTC)").fill("2030-05-01T18:00");
  await page.getByLabel("Ends (UTC)").fill("2030-05-01T20:00");
  await page.getByLabel("Capacity").fill("0");
  await page.getByRole("button", { name: "Create event" }).click();

  await expect(page.getByText("Capacity must be a whole number of at least 1")).toBeVisible();
  await expect(page.getByLabel("Title")).toHaveValue("Pottery Class");
  await expect(page.getByLabel("Description")).toHaveValue("Make a mug to take home.");
  await expect(page.getByLabel("Location")).toHaveValue("Art Room");
  await expect(page.getByLabel("Ends (UTC)")).toHaveValue("2030-05-01T20:00");
});

test("an edit that is refused keeps the new description too", async ({ page }) => {
  await page.goto("/cuttlefish/preview-login");
  await page.goto("/events/7/edit");

  await page.getByLabel("Description").fill("New agenda.");
  await page.getByLabel("Capacity").fill("0");
  await page.getByRole("button", { name: "Save changes" }).click();

  await expect(page.getByText("Capacity must be a whole number of at least 1")).toBeVisible();
  await expect(page.getByLabel("Description")).toHaveValue("New agenda.");
});
