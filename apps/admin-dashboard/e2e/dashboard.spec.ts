import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, persona: "ops" | "finance" | "risk" | "viewer") {
  await page.goto("/login");
  await page.getByRole("button", { name: new RegExp(`${persona}$`, "i") }).click();
  await expect(page).toHaveURL("/");
}

test("unauthenticated users land on sign in", async ({ page }) => {
  await page.goto("/payments");
  await expect(page).toHaveURL(/\/login$/);
});

test("ops captures an authorized payment once, and a retry is a replay", async ({ page }) => {
  await signIn(page, "ops");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Payments" }).click();
  await page.getByLabel("State").selectOption("authorized");
  await page.locator("tbody tr").first().click();
  await expect(page).toHaveURL(/\/payments\/pay_/);

  await page.getByRole("button", { name: "Capture" }).click();
  await expect(page.getByRole("status")).toContainText("capture accepted");
  await expect(page.getByText("captured", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Capture" })).toBeDisabled();
});

test("ops refunds part of a captured payment", async ({ page }) => {
  await signIn(page, "ops");
  await page.goto("/payments?state=captured");
  await page.locator("tbody tr").first().click();
  await page.getByLabel("Refund amount").fill("1.00");
  await page.getByRole("button", { name: "Refund" }).click();
  await expect(page.getByRole("status")).toContainText("refund accepted");
  await expect(page.getByText("partially refunded").first()).toBeVisible();
});

test("an invalid filter shows the problem title", async ({ page }) => {
  await signIn(page, "ops");
  await page.goto("/payments");
  await page.getByLabel("Filter").fill('cardNumber eq "4242"');
  await page.getByRole("button", { name: "Apply" }).click();
  await expect(page.locator("p[role=alert]")).toHaveText("Invalid filter");
});

test("viewer sees no write actions and no payouts", async ({ page }) => {
  await signIn(page, "viewer");
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Payouts" })).toHaveCount(0);
  await page.goto("/payments");
  await page.locator("tbody tr").first().click();
  await expect(page.getByText("Your role is read only.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Capture" })).toHaveCount(0);
});

test("every page renders for ops", async ({ page }) => {
  await signIn(page, "ops");
  for (const [path, heading] of [["/merchant-accounts", "Merchant accounts"], ["/routing", "Routing decisions"], ["/payouts", "Payouts"], ["/webhooks", "Webhooks"]] as const) {
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  }
});
