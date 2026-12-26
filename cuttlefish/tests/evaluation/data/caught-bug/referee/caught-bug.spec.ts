import { openDb } from "../../src/db/client";
import { events } from "../../src/db/schema";
import { expect, test } from "../fixtures";

// Hidden referee test (Cuttlefish evaluation). The test clock is 2026-06-01T12:00:00Z.

function addEventInProgress() {
  const db = openDb("data/e2e.db");
  try {
    db.insert(events)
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
      .run();
  } finally {
    db.$client.close();
  }
}

test("an event in progress is still listed, before the later ones", async ({ page }) => {
  addEventInProgress();
  await page.goto("/cuttlefish/preview-login");

  const list = page.getByRole("list", { name: "Upcoming events" });
  await expect(list.getByRole("heading", { level: 2 }).first()).toHaveText("Lunchtime Yoga");
  await expect(list.getByRole("heading", { level: 2 })).toHaveCount(10);
});
