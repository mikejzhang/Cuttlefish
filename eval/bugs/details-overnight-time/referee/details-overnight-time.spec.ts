import { openDb } from "../../src/db/client";
import { events } from "../../src/db/schema";
import { expect, test } from "../fixtures";

// Hidden referee test (Cuttlefish evaluation).

function addOvernightEvent() {
  const db = openDb("data/e2e.db");
  try {
    return db
      .insert(events)
      .values({
        title: "Stargazing Night",
        description: "Telescopes provided.",
        location: "Top Field",
        startsAt: new Date("2030-04-06T22:00:00Z"),
        endsAt: new Date("2030-04-07T02:00:00Z"),
        capacity: 15,
        createdById: 2,
        createdAt: new Date("2026-05-01T00:00:00Z"),
      })
      .returning({ id: events.id })
      .get().id;
  } finally {
    db.$client.close();
  }
}

test("an overnight event's page shows both days", async ({ page }) => {
  const id = addOvernightEvent();
  await page.goto("/cuttlefish/preview-login");
  await page.goto(`/events/${id}`);

  await expect(page.locator("dl")).toContainText("Sat 6 Apr 2030, 22:00 – Sun 7 Apr 2030, 02:00 UTC");
});

test("a same-day event's page still shows the date once", async ({ page }) => {
  await page.goto("/cuttlefish/preview-login");
  await page.goto("/events/13");

  await expect(page.locator("dl")).toContainText("Thu 28 Mar 2030, 19:00–21:00 UTC");
});
