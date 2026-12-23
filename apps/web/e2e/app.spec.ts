import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

async function axe(page: import("@playwright/test").Page) {
  const r = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  expect(r.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
}

test("empty state offers example questions and passes axe", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Ask Pakistan/);
  await expect(page.getByRole("button", { name: "Ask", exact: true })).toBeDisabled();
  await expect(page.getByRole("heading", { name: "Try one of these" })).toBeVisible();
  await axe(page);
});

test("an answer shows status, table, citations and opens the source beside it", async ({ page }) => {
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.goto("/");
  await page.getByLabel("Your question").fill("Which company had the highest revenue?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText("Partly answered")).toBeVisible();
  const table = page.getByRole("table", { name: "Figures behind the answer" });
  await expect(table.getByRole("rowheader", { name: /Example Cement B/ })).toBeVisible();
  await expect(table.getByText("pending review")).toBeVisible();
  await axe(page);

  const cite = page.getByRole("button", { name: /^Source c1: Example Cement A FY2026 report, page 1/ }).first();
  await cite.click();
  const viewer = page.getByRole("complementary", { name: /Example Cement A FY2026 report, page 1/ });
  await expect(viewer).toBeVisible();
  await expect(viewer.getByText("1,000,000")).toBeVisible();
  await expect(viewer.locator("canvas")).toBeVisible();
  await expect(cite).toHaveAttribute("aria-current", "true");
  await viewer.getByRole("button", { name: /Close/ }).click();
  await expect(viewer).toBeHidden();
  await expect(cite).toBeFocused();

  // Escape closes the side panel too, and focus goes back to the citation.
  await cite.click();
  await expect(viewer).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(viewer).toBeHidden();
  await expect(cite).toBeFocused();
});

test("at narrow widths the source opens as a modal dialog", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByLabel("Your question").fill("highest revenue");
  await page.keyboard.press("Enter");
  await page.getByRole("button", { name: /^Source c1/ }).first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
});

test("a refusal is shown as not answered", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Your question").fill("give me advice");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText("Not answered")).toBeVisible();
  await expect(page.getByText("I can't give investment advice.")).toBeVisible();
});

test("rate limiting and failures are announced with a way forward", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Your question").fill("busy please");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Too many questions");
  await expect(page.getByRole("button", { name: /Wait \d+s/ })).toBeDisabled();

  await page.goto("/");
  await page.getByLabel("Your question").fill("broken please");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("Something went wrong");
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
});

test("health page shows live figures and pending gold labels, and passes axe", async ({ page }) => {
  await page.goto("/health");
  await expect(page.getByRole("heading", { level: 1, name: "System health" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Health" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(page.getByRole("heading", { name: "Open pipeline failures" })).toBeVisible();
  await expect(page.getByText("metric_not_found")).toBeVisible();
  await expect(page.getByText("pending gold labels").first()).toBeVisible();
  await expect(page.getByText("not run yet").first()).toBeVisible();
  await axe(page);
});
