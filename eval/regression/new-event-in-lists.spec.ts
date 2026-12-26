import { expect, test } from "../fixtures";

// Hidden regression test (Cuttlefish evaluation). A new event appears, in date order,
// on the upcoming list and in its creator's "Events I created".

test("a new event shows up in date order on the lists", async ({ page }) => {
  await page.goto("/cuttlefish/preview-login"); // Alice
  await page.goto("/events/new");
  await page.getByLabel("Title").fill("Pottery Class");
  await page.getByLabel("Description").fill("Make a mug to take home.");
  await page.getByLabel("Location").fill("Art Room");
  await page.getByLabel("Starts (UTC)").fill("2030-01-20T18:00");
  await page.getByLabel("Ends (UTC)").fill("2030-01-20T20:00");
  await page.getByLabel("Capacity").fill("8");
  await page.getByRole("button", { name: "Create event" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Pottery Class");

  await page.goto("/");
  const upcoming = page.getByRole("list", { name: "Upcoming events" }).getByRole("heading");
  await expect(upcoming.nth(0)).toHaveText("Board Game Evening");
  await expect(upcoming.nth(1)).toHaveText("Pottery Class");

  await page.goto("/my-events");
  await expect(page.getByRole("list", { name: "Events I created" }).getByRole("heading")).toHaveText([
    "New Year Kickoff",
    "Summer Barbecue",
    "Pottery Class",
    "Annual General Meeting",
    "Film Night",
  ]);
});
