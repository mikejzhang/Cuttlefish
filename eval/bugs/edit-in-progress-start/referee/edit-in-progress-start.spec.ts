import { openDb } from "../../src/db/client";
import { events } from "../../src/db/schema";
import { expect, test } from "../fixtures";

// Hidden referee test (Cuttlefish evaluation). The test clock is 2026-06-01T12:00:00Z.

function addAlicesEventInProgress() {
  const db = openDb("data/e2e.db");
  try {
    return db
      .insert(events)
      .values({
        title: "Lunchtime Yoga",
        description: "Bring a mat.",
        location: "Studio",
        startsAt: new Date("2026-06-01T11:00:00Z"),
        endsAt: new Date("2026-06-01T13:00:00Z"),
        capacity: 10,
        createdById: 1,
        createdAt: new Date("2026-05-01T00:00:00Z"),
      })
      .returning({ id: events.id })
      .get().id;
  } finally {
    db.$client.close();
  }
}

test("an event in progress can be edited without changing its start", async ({ page }) => {
  const id = addAlicesEventInProgress();
  await page.goto("/cuttlefish/preview-login");
  await page.goto(`/events/${id}/edit`);

  await page.getByLabel("Location").fill("Garden");
  await page.getByRole("button", { name: "Save changes" }).click();

  await expect(page).toHaveURL(`/events/${id}`);
  await expect(page.locator("dl")).toContainText("Garden");
});

test("moving the start into the past is still refused", async ({ page }) => {
  const id = addAlicesEventInProgress();
  await page.goto("/cuttlefish/preview-login");
  await page.goto(`/events/${id}/edit`);

  await page.getByLabel("Starts (UTC)").fill("2026-06-01T10:00");
  await page.getByRole("button", { name: "Save changes" }).click();

  await expect(page.getByText("The start must be in the future")).toBeVisible();
});
