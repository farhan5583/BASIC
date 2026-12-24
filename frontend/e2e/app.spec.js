import { expect, test } from "@playwright/test";

test("register, calculate, persist across reload, filter, delete, and logout", async ({ page }) => {
  const email = `e2e_${Date.now()}@test.local`;
  const password = "password123";

  await page.goto("/");
  await page.getByRole("tab", { name: "Create Account" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Create Account" }).click();

  await expect(page.getByRole("heading", { name: "Saved History" })).toBeVisible();

  // Tap 12 ÷ 4 =
  const calc = page.getByRole("region", { name: "Calculator" });
  await calc.getByRole("button", { name: "1", exact: true }).click();
  await calc.getByRole("button", { name: "2", exact: true }).click();
  await calc.getByRole("button", { name: "÷", exact: true }).click();
  await calc.getByRole("button", { name: "4", exact: true }).click();
  await calc.getByRole("button", { name: "=", exact: true }).click();

  const row = page.locator(".history-row").first();
  await expect(row.locator(".row-result")).toHaveText("3");

  // Reload proves HttpOnly cookie session + Postgres persistence
  await page.reload();
  await expect(page.locator(".history-row").first().locator(".row-result")).toHaveText("3");

  // Filter by ÷
  await page.getByRole("group", { name: "Filter history by operator" }).getByRole("button", { name: "÷" }).click();
  await expect(page.locator(".history-row")).toHaveCount(1);

  // Delete row and verify confirmation toast
  await page.getByRole("button", { name: /Delete 12 \/ 4/ }).click();
  await expect(page.locator(".toast")).toContainText("Deleted");
  await expect(page.getByText("No matching calculations.")).toBeVisible();

  // Logout returns to sign-in card
  await page.locator(".logout-main").click();
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
});
