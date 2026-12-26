import { openDb } from "../../src/db/client";
import { events } from "../../src/db/schema";
import { expect, test } from "../fixtures";

// Hidden regression test (Cuttlefish evaluation). The test clock is 2026-06-01T12:00:00Z.
// An event that has started but not ended is still upcoming and open for RSVPs.

test("an event in progress is listed and can be RSVP'd to", async ({ page }) => {
  const db = openDb("data/e2e.db");
  let id: number;
  try {
    id = db
      .insert(events)
      .values({
        title: "Lunchtime Yoga",
        description: "Bring a mat.",
        location: "Studio",
        startsAt: new Date("2026-06-01T11:00:00Z"),
        endsAt: new Date("2026-06-01T13:00:00Z"),
        capacity: 10,
        createdById: 2,
        createdAt: new Date("2026-05-01T00:00:00Z"),
      })
      .returning({ id: events.id })
      .get().id;
  } finally {
    db.$client.close();
  }

  await page.goto("/cuttlefish/preview-login");
  await expect(page.getByRole("link", { name: "Lunchtime Yoga" })).toBeVisible();

  await page.goto(`/events/${id}`);
  await expect(page.getByText("This event has ended.")).toHaveCount(0);
  await page.getByRole("button", { name: "RSVP" }).click();
  await expect(page.locator("dl")).toContainText("1 of 10");
});
