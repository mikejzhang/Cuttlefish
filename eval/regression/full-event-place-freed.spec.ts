import { expect, signInAs, test } from "../fixtures";

// Hidden regression test (Cuttlefish evaluation). Wine Tasting (13) is full (3 of 3)
// and Dave is going. When he cancels, the place is free for someone else.

test("a place freed in a full event can be taken by another member", async ({ page, context }) => {
  await signInAs(page, "dave@example.com");
  await page.goto("/events/13");
  await page.getByRole("button", { name: "Cancel RSVP" }).click();
  await expect(page.locator("dl")).toContainText("2 of 3");

  await context.clearCookies();
  await page.goto("/cuttlefish/preview-login"); // Alice
  await page.goto("/events/13");
  await expect(page.getByText("This event is full.")).toHaveCount(0);
  await page.getByRole("button", { name: "RSVP" }).click();
  await expect(page.locator("dl")).toContainText("3 of 3");
  await expect(page.getByText("You're going.")).toBeVisible();
});
