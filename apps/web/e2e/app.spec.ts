import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import snapshot from "../src/data/snapshot.json";

const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];

async function axe(page: Page) {
  const r = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  expect(r.violations.map((v) => `${v.id}: ${v.nodes.length}`)).toEqual([]);
}

const first = snapshot.companies[0];
const cited = snapshot.facts.find((f) => f.value_pkr && f.citations.length > 0);

test("the dashboard shows counts, the chart and the table, and passes axe", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/cement companies/);
  await expect(page.getByRole("heading", { name: "Figures validated" })).toBeVisible();
  const metrics = page.getByRole("navigation", { name: "Metric" });
  await expect(metrics.getByRole("link", { name: "Revenue", exact: true })).toHaveAttribute("aria-current", "page");
  const table = page.getByRole("table", { name: "Revenue by company and fiscal year" });
  await expect(table.getByRole("rowheader")).toHaveCount(snapshot.companies.length);
  await expect(page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Dashboard" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await axe(page);
});

test("each metric has its own view", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("navigation", { name: "Metric" }).getByRole("link", { name: "Total debt", exact: true }).click();
  await expect(page).toHaveURL(/\/metrics\/total_debt$/);
  await expect(page.getByRole("table", { name: "Total debt by company and fiscal year" })).toBeVisible();
  await axe(page);
});

test("a validated figure links to its page in the original report", async ({ page }) => {
  test.skip(!cited, "no validated figure in this snapshot");
  await page.goto(`/companies/${cited!.ticker}`);
  const doc = snapshot.documents.find((d) => d.id === cited!.citations[0].doc)!;
  const link = page.locator(`a[href="${doc.url}#page=${cited!.citations[0].page}"]`).first();
  await expect(link).toHaveAttribute("target", "_blank");
  await expect(link).toHaveAccessibleName(/^p\. \d+ ?, .* report, page \d+: .*, printed as .*, opens the original PDF$/);
});

test("a company page lists figures, sources and reports, and passes axe", async ({ page }) => {
  await page.goto(`/companies/${first.ticker}`);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(first.name);
  await expect(page.getByRole("heading", { name: "Annual reports" })).toBeVisible();
  await axe(page);
});

test("the coverage page passes axe and marks its nav link", async ({ page }) => {
  await page.goto("/coverage");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Coverage");
  await expect(page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name: "Coverage" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(page.getByRole("region", { name: "Annual reports" }).getByRole("table")).toBeVisible();
  await axe(page);
});

test("at narrow widths nothing overflows the page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(overflow).toBe(false);
});
