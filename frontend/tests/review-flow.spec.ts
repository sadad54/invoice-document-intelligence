import { expect, test } from "@playwright/test";
import path from "node:path";

// Happy path a reviewer follows: upload -> processed -> open -> see evidence -> correct a field -> approve.
const SAMPLE = path.resolve(__dirname, "../../backend/eval/data/pdf/inv0003.pdf");

test("upload, review evidence, correct and approve an invoice", async ({ page }) => {
  await page.goto("/upload");
  await page.getByTestId("file-input").setInputFiles(SAMPLE);

  const row = page.getByTestId("upload-row").first();
  await expect(row.getByText(/^(needs review|completed)$/)).toBeVisible({ timeout: 90_000 });
  await row.getByRole("link", { name: "Open" }).click();

  // Clicking a field shows the verbatim evidence it was extracted from.
  await page.getByTestId("field-invoice_number").click();
  await expect(page.getByText(/^Evidence:/)).toBeVisible();

  // Correct the buyer and approve; the record is re-validated and the edit lands in the audit trail.
  const buyer = page.getByTestId("input-buyer_name");
  await buyer.fill("Playwright Test Buyer Ltd");
  await page.getByTestId("approve").click();
  await expect(page.getByText("approved").first()).toBeVisible({ timeout: 15_000 });
  // Wait until the saved record (with its audit entries) is back from the server, then open the trail.
  const trail = page.getByRole("button", { name: /Show audit trail \([1-9]\d*\)/ });
  await expect(trail).toBeVisible({ timeout: 15_000 });
  await trail.click();
  await expect(page.getByRole("listitem").filter({ hasText: "Playwright Test Buyer Ltd" })).toBeVisible();
});
