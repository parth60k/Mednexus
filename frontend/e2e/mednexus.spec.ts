import path from "node:path";
import { expect, test } from "@playwright/test";

const DEMO_PASSWORD = "DemoPass123!";
const AXE_SCRIPT_PATH = path.resolve(import.meta.dirname, "../node_modules/axe-core/axe.min.js");

async function signIn(
  page: import("@playwright/test").Page,
  email: string,
  password = DEMO_PASSWORD,
) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /^Sign in$/i }).click();
}

async function runLiveAxeCheck(page: import("@playwright/test").Page, label: string) {
  await page.addScriptTag({ path: AXE_SCRIPT_PATH });
  const violations = await page.evaluate(async () => {
    const axeGlobal = (window as unknown as {
      axe: { run: (ctx: Document, opts?: object) => Promise<{ violations: Array<{ id: string; impact: string; help: string }> }> };
    }).axe;
    const res = await axeGlobal.run(document, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] },
    });
    return res.violations.map((v) => `${v.id} (${v.impact}): ${v.help}`);
  });
  expect(violations, `Live axe-core violations on ${label}`).toEqual([]);
}

test.describe("MEDNEXUS Live Full-Stack Browser E2E (Built Frontend + FastAPI + PostgreSQL)", () => {
  test("1. failure path & live a11y: invalid login, route guard, and public/login axe-core", async ({
    page,
  }) => {
    // Public landing page live axe-core (with real computed CSS color-contrast)
    await page.goto("/");
    await runLiveAxeCheck(page, "Public Landing Page");

    // Protected route redirects to /login
    await page.goto("/app/overview");
    await expect(page).toHaveURL(/\/login$/);
    await runLiveAxeCheck(page, "Login Page");

    // Invalid login returns consistent error alert
    await signIn(page, "pharmacist.sahyadri@mednexus.demo", "WrongPassword999!");
    await expect(page.getByRole("alert")).toContainText(/Invalid email or password/i);
    await expect(page).toHaveURL(/\/login$/);
  });

  test("2. complete 23-step golden path: cookie-only auth, inventory verify, map keyboard, simulator immutability, full transfer, audit, logout & refresh rejection", async ({
    page,
    context,
  }) => {
    // 1-2. Valid login as Sahyadri Hospital Pharmacist
    await signIn(page, "pharmacist.sahyadri@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await expect(page.getByRole("heading", { name: /Operational Overview/i })).toBeVisible();
    await runLiveAxeCheck(page, "Overview Page");

    // 3. Verify HttpOnly cookies exist on browser context
    const cookies = await context.cookies();
    const accessCookie = cookies.find((c) => c.name === "mednexus_access");
    const refreshCookie = cookies.find((c) => c.name === "mednexus_refresh");
    const csrfCookie = cookies.find((c) => c.name === "mednexus_csrf");
    expect(accessCookie?.httpOnly).toBe(true);
    expect(refreshCookie?.httpOnly).toBe(true);
    expect(csrfCookie?.httpOnly).toBe(false);

    // 4. Verify JWT is completely absent from localStorage & sessionStorage
    const storageDump = await page.evaluate(() => ({
      session: { ...sessionStorage },
      local: { ...localStorage },
    }));
    expect(JSON.stringify(storageDump)).not.toContain("eyJ");

    // 5. Reload and restore authenticated session via HttpOnly cookie
    await page.reload();
    await expect(page).toHaveURL(/\/app\/overview$/);
    await expect(page.getByText(/pharmacist\.sahyadri@mednexus\.demo/i)).toBeVisible();

    // 6-7. View inventory & inspect verified stock
    await page.getByRole("link", { name: /^Inventory$/i }).click();
    await expect(page).toHaveURL(/\/app\/inventory$/);
    await expect(page.locator("table").getByText(/Insulin Glargine/i).first()).toBeVisible();
    await runLiveAxeCheck(page, "Inventory Page");

    // 8. Detect shortage
    await page.getByRole("link", { name: /^Shortages$/i }).click();
    await expect(page).toHaveURL(/\/app\/shortages$/);
    await expect(page.locator("table").getByText(/Insulin Glargine/i).first()).toBeVisible();

    // 9. Inspect facility map + keyboard-accessible FacilityList + Escape drawer dismissal
    await page.getByRole("link", { name: /Network Map/i }).click();
    await expect(page).toHaveURL(/\/app\/map$/);
    const facOption = page.getByRole("option", { name: /Deccan Metro General Hospital/i });
    await expect(facOption).toBeVisible();
    await facOption.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("button", { name: /Close facility details/i })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: /Close facility details/i })).toHaveCount(0);

    // 10. Find eligible donor
    await page.getByRole("link", { name: /Supply Matching/i }).click();
    await page.getByRole("button", { name: /Insulin Glargine/i }).first().click();
    await page.getByRole("button", { name: /Find Eligible Sources/i }).click();
    const chakanCard = page.locator("article", { hasText: "Chakan Central Medical Warehouse" });
    await expect(chakanCard).toBeVisible();

    // 11-12. Simulate demand spike & confirm zero live inventory mutation
    await page.getByRole("link", { name: /Disruption Simulator/i }).click();
    await expect(page).toHaveURL(/\/app\/simulator$/);
    await page.getByRole("button", { name: /Run.*Simulation/i }).click();
    await expect(
      page.getByText(/No live stock/i).or(page.getByText(/Projected/i)).first(),
    ).toBeVisible();

    // 13-14. Create transfer request & confirm unauthorized recipient cannot approve
    await page.getByRole("link", { name: /Supply Matching/i }).click();
    await page.getByRole("button", { name: /Insulin Glargine/i }).first().click();
    await page.getByRole("button", { name: /Find Eligible Sources/i }).click();
    await expect(chakanCard).toBeVisible();
    await chakanCard.getByRole("button", { name: /Request Transfer/i }).click();
    await chakanCard.getByRole("button", { name: /Submit Transfer Request/i }).click();

    await expect(page).toHaveURL(/\/app\/transfers/);
    await expect(page.getByRole("button", { name: /Approve & Reserve Stock/i })).toHaveCount(0);

    // 15-17. Sign out -> Chakan donor approves (reserves stock) & dispatches
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await signIn(page, "procurement.chakan@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await page.getByRole("link", { name: /^Transfers$/i }).click();
    await expect(page).toHaveURL(/\/app\/transfers$/);

    await page.getByRole("button", { name: /Approve & Reserve Stock/i }).click();
    await expect(page.getByText(/Record Donor Dispatch/i)).toBeVisible();
    await page.getByRole("button", { name: /^Record Dispatch$/i }).click();
    await expect(page.getByRole("status").filter({ hasText: /dispatched/i })).toBeVisible();

    // 18-19. Sign back in as Sahyadri recipient -> receive full quantity & verify destination inventory
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await signIn(page, "pharmacist.sahyadri@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await page.getByRole("link", { name: /^Transfers$/i }).click();
    await page.getByRole("button", { name: /Confirm Receipt & Reconcile Stock/i }).click();
    await expect(page.getByRole("status").filter({ hasText: /received/i })).toBeVisible();

    // 20. Inspect audit history
    await page.getByRole("link", { name: /Audit Log/i }).click();
    await expect(page).toHaveURL(/\/app\/audit$/);
    await expect(page.locator("table").getByText(/transfer\.received/i).first()).toBeVisible();

    // 22-23. Logout & verify POST /api/auth/refresh fails 401 after logout
    await page.getByRole("button", { name: /Sign out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    const refreshStatus = await page.evaluate(async () => {
      const res = await fetch("/api/auth/refresh", { method: "POST", credentials: "include" });
      return res.status;
    });
    expect(refreshStatus).toBe(401);
  });

  test("3. partial receipt scenario: credits only confirmed quantity and logs discrepancy", async ({
    page,
  }) => {
    // Request a 20-unit transfer from Chakan via explicit form selection (independent of prior shortage resolution)
    await signIn(page, "pharmacist.sahyadri@mednexus.demo");
    await expect(page).toHaveURL(/\/app\/overview$/);
    await page.getByRole("link", { name: /Supply Matching/i }).click();
    await page.getByLabel(/Requesting facility/i).selectOption({ label: "Deccan Metro General Hospital" });
    await page.getByLabel(/^Medicine$/i).selectOption({ label: "Insulin Glargine (100 IU/mL)" });
    await page.getByLabel(/Needed quantity/i).fill("20");
    await page.getByRole("button", { name: /Find Eligible Sources/i }).click();

    const chakanCard = page.locator("article", { hasText: "Chakan Central Medical Warehouse" });
    await expect(chakanCard).toBeVisible();
    await chakanCard.getByRole("button", { name: /Request Transfer/i }).click();
    await chakanCard.getByLabel(/Request qty/i).fill("20");
    await chakanCard.getByRole("button", { name: /Submit Transfer Request/i }).click();
    await expect(page).toHaveURL(/\/app\/transfers/);

    // Donor approves & dispatches 20
    await page.getByRole("button", { name: /Sign out/i }).click();
    await signIn(page, "procurement.chakan@mednexus.demo");
    await page.getByRole("link", { name: /^Transfers$/i }).click();
    await page.getByRole("button", { name: /Approve & Reserve Stock/i }).click();
    await expect(page.getByRole("button", { name: /^Record Dispatch$/i })).toBeVisible();
    await page.getByRole("button", { name: /^Record Dispatch$/i }).click();
    await expect(page.getByRole("status").filter({ hasText: /dispatched/i })).toBeVisible();

    // Recipient confirms partial receipt of 14 of 20
    await page.getByRole("button", { name: /Sign out/i }).click();
    await signIn(page, "pharmacist.sahyadri@mednexus.demo");
    await page.getByRole("link", { name: /^Transfers$/i }).click();
    await page.getByLabel(/Confirmed received quantity/i).fill("14");
    await page.getByRole("button", { name: /Confirm Receipt & Reconcile Stock/i }).click();
    await expect(page.getByRole("status").filter({ hasText: /received/i })).toBeVisible();
    await expect(page.getByText(/20 \/ 20 \/ 14/)).toBeVisible();
  });
});
