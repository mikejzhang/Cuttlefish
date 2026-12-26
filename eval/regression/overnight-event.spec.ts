import { openDb } from "../../src/db/client";
import { events, rsvps } from "../../src/db/schema";
import { expect, test } from "../fixtures";

// Hidden regression test (Cuttlefish evaluation). Overnight events show both days
// everywhere they are listed.

const BOTH_DAYS = "Sat 6 Apr 2030, 22:00 – Sun 7 Apr 2030, 02:00 UTC";

test("an overnight event shows both days on the lists", async ({ page }) => {
  const db = openDb("data/e2e.db");
  try {
    const id = db
      .insert(events)
      .values({
        title: "Stargazing Night",
        description: "Telescopes provided.",
        location: "Top Field",
        startsAt: new Date("2030-04-06T22:00:00Z"),
        endsAt: new Date("2030-04-07T02:00:00Z"),
        capacity: 15,
        createdById: 1,
        createdAt: new Date("2026-05-01T00:00:00Z"),
      })
      .returning({ id: events.id })
      .get().id;
    db.insert(rsvps)
      .values({ userId: 1, eventId: id, createdAt: new Date("2026-05-02T00:00:00Z") })
      .run();
  } finally {
    db.$client.close();
  }

  await page.goto("/cuttlefish/preview-login");
  const upcoming = page.getByRole("list", { name: "Upcoming events" });
  await expect(upcoming.getByRole("listitem").filter({ hasText: "Stargazing Night" })).toContainText(
    BOTH_DAYS,
  );

  await page.goto("/my-events");
  for (const name of ["Events I created", "Events I'm going to"]) {
    const item = page
      .getByRole("list", { name })
      .getByRole("listitem")
      .filter({ hasText: "Stargazing Night" });
    await expect(item).toContainText(BOTH_DAYS);
  }
});
