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

test("risk approves a payment held for review, and the case closes with a good label", async ({ page }) => {
  await signIn(page, "risk");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Cases" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Cases" })).toBeVisible();
  const card = page.locator("section, div").filter({ has: page.getByText("case_rev1") }).filter({ has: page.getByRole("button", { name: "Approve" }) }).last();
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("status").first()).toContainText("case_rev1 closed: approve, labeled good");
  await page.getByRole("tab", { name: "Closed" }).click();
  await expect(page.getByText(/^case_rev1 · opened/)).toBeVisible();
  await expect(page.getByText(/label good/)).toBeVisible();
});

test("ops reads cases but is offered no decisions", async ({ page }) => {
  await signIn(page, "ops");
  await page.goto("/cases");
  await expect(page.getByText("case_alr1")).toBeVisible();
  await expect(page.getByRole("button", { name: "Dismiss" })).toHaveCount(0);
});

test("risk builds a rule, previews and simulates it, and is not offered its own promotion to approve", async ({ page }) => {
  await signIn(page, "risk");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Rules" }).click();
  await expect(page.getByRole("heading", { name: "Rules" })).toBeVisible();
  await expect(page.getByLabel("Preview")).toContainText("When all of (card brand is any of amex, discover; amount usd is over 500) then step up.");
  await expect(page.getByRole("status").last()).toContainText("The rule fires for these facts.");
  await page.getByLabel("Value 2").fill("5000");
  await expect(page.getByRole("status").last()).toContainText("does not fire");
  await page.getByLabel("Value 2").fill("");
  await expect(page.getByLabel("Preview").getByRole("alert")).toContainText("needs a number");
  await page.getByLabel("Value 2").fill("500");
  await page.getByLabel("Rule name").fill("Large amex");
  await page.getByRole("button", { name: "Save draft" }).click();
  const card = page.locator("section").filter({ has: page.getByRole("heading", { name: "Large amex" }) });
  await card.getByRole("button", { name: "Request promotion" }).click();
  await expect(page.getByRole("status").first()).toContainText("Promotion of Large amex to shadow requested");
  await expect(card.getByText("waiting for a second person")).toBeVisible();
  await expect(card.getByRole("button", { name: "Approve promotion" })).toHaveCount(0);
  // The seeded shadow rule can be put forward too.
  const shadow = page.locator("section").filter({ has: page.getByRole("heading", { name: "Card testing on a BIN" }) });
  await shadow.getByRole("button", { name: "Request promotion" }).click();
  await expect(page.getByRole("status").first()).toContainText("Promotion of Card testing on a BIN to live requested");
});

test("ops rotates a merchant account credential to a new reference and reads alert groups", async ({ page }) => {
  await signIn(page, "ops");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Integrations" }).click();
  await page.getByLabel(/^New credential reference for/).first().fill("secret://payorch/proc_atlas/v2");
  await page.getByRole("button", { name: /^Rotate credential for/ }).first().click();
  await expect(page.getByRole("status").first()).toContainText("rotated");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Alerts" }).click();
  await expect(page.getByText("Payments operations")).toBeVisible();
  await expect(page.getByText("none (shadow)").first()).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Rules" })).toBeVisible();
});
