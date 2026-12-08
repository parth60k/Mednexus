import { expect, test } from "@playwright/test";

const DEMO_PASSWORD = "DemoPass123!";

async function signIn(page: import("@playwright/test").Page, email: string, password = DEMO_PASSWORD) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /^Sign in$/i }).click();
}

test.describe("MEDNEXUS Live Full-Stack Browser E2E (Built Frontend + FastAPI + PostgreSQL)", () => {
  test("failure path: rejects invalid credentials and protects authenticated routes", async ({
    page,
  }) => {
    await page.goto("/app/overview");
    await expect(page).toHaveURL(/\/login$/);

    await signIn(page, "pharmacist.sahyadri@mednexus.demo", "WrongPassword999!");
    await expect(page.getByRole("alert")).toContainText(/Invalid email or password/i);
    await expect(page).toHaveURL(/\/login$/);
  });

  test("golden path: HttpOnly cookie login, reload restore, inventory, shortages, matching, simulator, full transfer lifecycle & audit", async ({
    page,
  }) => {
    // 1. Sign in as Sahyadri Hospital Pharmacist
    await signIn(page, "pharmacist.sahyadri@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await expect(page.getByRole("heading", { name: /Operational Overview/i })).toBeVisible();

    // Verify ZERO bearer JWT stored in sessionStorage or localStorage (HttpOnly cookie auth)
    const storageDump = await page.evaluate(() => ({
      session: { ...sessionStorage },
      local: { ...localStorage },
    }));
    expect(JSON.stringify(storageDump)).not.toContain("eyJ");

    // 2. Reload page -> session restores automatically via HttpOnly cookie
    await page.reload();
    await expect(page).toHaveURL(/\/app\/overview$/);
    await expect(page.getByText(/pharmacist\.sahyadri@mednexus\.demo/i)).toBeVisible();

    // 3. Facility-scoped inventory
    await page.getByRole("link", { name: /^Inventory$/i }).click();
    await expect(page).toHaveURL(/\/app\/inventory$/);
    await expect(page.locator("table").getByText(/Insulin Glargine/i).first()).toBeVisible();

    // 4. Shortage discovery -> click Find Donors on Insulin Glargine
    await page.getByRole("link", { name: /^Shortages$/i }).click();
    await expect(page).toHaveURL(/\/app\/shortages$/);
    await expect(page.locator("table").getByText(/Insulin Glargine/i).first()).toBeVisible();
    await page.getByRole("button", { name: /Find Donors/i }).first().click();

    // 5. Supply matching -> click Insulin Glargine shortage quick-select & submit
    await expect(page).toHaveURL(/\/app\/matching/);
    await page.getByRole("button", { name: /Insulin Glargine/i }).first().click();
    await page.getByRole("button", { name: /Find Eligible Sources/i }).click();
    await expect(page.getByText(/Chakan Central Medical Warehouse/i).first()).toBeVisible();

    // 6. Non-mutating Disruption Simulator
    await page.getByRole("link", { name: /Disruption Simulator/i }).click();
    await expect(page).toHaveURL(/\/app\/simulator$/);
    await page.getByRole("button", { name: /Run.*Simulation/i }).click();
    await expect(
      page.getByText(/No live stock/i).or(page.getByText(/Projected/i)).first(),
    ).toBeVisible();

    // 7. Create transfer request from Chakan Central Medical Warehouse
    await page.getByRole("link", { name: /Supply Matching/i }).click();
    await page.getByRole("button", { name: /Insulin Glargine/i }).first().click();
    await page.getByRole("button", { name: /Find Eligible Sources/i }).click();
    const chakanCard = page.locator("article", { hasText: "Chakan Central Medical Warehouse" });
    await expect(chakanCard).toBeVisible();
    await chakanCard.getByRole("button", { name: /Request Transfer/i }).click();
    await chakanCard.getByRole("button", { name: /Submit Transfer Request/i }).click();

    // Lands on /app/transfers -> Recipient pharmacist MUST NOT see donor approval controls
    await expect(page).toHaveURL(/\/app\/transfers/);
    await expect(page.getByRole("button", { name: /Approve & Reserve Stock/i })).toHaveCount(0);

    // 8. Sign out & sign in as Chakan Donor Procurement Officer -> Approve & Dispatch
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await signIn(page, "procurement.chakan@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await page.getByRole("link", { name: /^Transfers$/i }).click();
    await expect(page).toHaveURL(/\/app\/transfers$/);

    const approveBtn = page.getByRole("button", { name: /Approve & Reserve Stock/i });
    await expect(approveBtn).toBeVisible();
    await approveBtn.click();
    await expect(page.getByText(/Record Donor Dispatch/i)).toBeVisible();

    await page.getByRole("button", { name: /^Record Dispatch$/i }).click();
    await expect(page.getByRole("status").filter({ hasText: /dispatched/i })).toBeVisible();

    // 9. Sign out & sign back in as Sahyadri Recipient -> Confirm Receipt
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await signIn(page, "pharmacist.sahyadri@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await page.getByRole("link", { name: /^Transfers$/i }).click();

    const receiveBtn = page.getByRole("button", { name: /Confirm Receipt & Reconcile Stock/i });
    await expect(receiveBtn).toBeVisible();
    await receiveBtn.click();
    await expect(page.getByRole("status").filter({ hasText: /received/i })).toBeVisible();

    // 10. Audit trail verification
    await page.getByRole("link", { name: /Audit Log/i }).click();
    await expect(page).toHaveURL(/\/app\/audit$/);
    await expect(page.locator("table").getByText(/transfer\.received/i).first()).toBeVisible();
  });
});
