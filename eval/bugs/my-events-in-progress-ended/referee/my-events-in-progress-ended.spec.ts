import { openDb } from "../../src/db/client";
import { events, rsvps } from "../../src/db/schema";
import { expect, test } from "../fixtures";

// Hidden referee test (Cuttlefish evaluation). The test clock is 2026-06-01T12:00:00Z.
// Alice (user 1, the preview account) created the event and is going to it.

function addAlicesEventInProgress() {
  const db = openDb("data/e2e.db");
  try {
    const row = db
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
      .get();
    db.insert(rsvps)
      .values({ userId: 1, eventId: row.id, createdAt: new Date("2026-05-02T00:00:00Z") })
      .run();
  } finally {
    db.$client.close();
  }
}

test("an event in progress isn't marked Ended; finished ones still are", async ({ page }) => {
  addAlicesEventInProgress();
  await page.goto("/cuttlefish/preview-login");
  await page.goto("/my-events");

  for (const name of ["Events I created", "Events I'm going to"]) {
    const list = page.getByRole("list", { name });
    const yoga = list.getByRole("listitem").filter({ hasText: "Lunchtime Yoga" });
    await expect(yoga).toHaveCount(1);
    await expect(yoga).not.toContainText("Ended");
    const barbecue = list.getByRole("listitem").filter({ hasText: "Summer Barbecue" });
    await expect(barbecue).toContainText("Ended");
  }
});
