import { expect, test } from "@playwright/test";

const baseSummary = {
  resource_counts: {
    Patient: 1,
    Observation: 2,
    Immunization: 1,
    DocumentReference: 1,
  },
  processed_mail: 1,
  demo_controls_enabled: false,
  recent_ingests: [
    {
      resource_type: "DocumentReference",
      source: "smtp",
      ingested_at: "2026-07-16T12:00:00+00:00",
    },
    {
      resource_type: "Observation",
      source: "demo-seed",
      ingested_at: "2026-07-16T11:59:00+00:00",
    },
  ],
};

test("renders the safe live system map and component details", async ({ page }) => {
  await page.route("**/status/summary", (route) =>
    route.fulfill({ contentType: "application/json", json: baseSummary }),
  );
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "Pipeline cockpit" })).toBeVisible();
  await expect(page.getByText("Normalized resources").first()).toBeVisible();
  await expect(page.getByText("5", { exact: true }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: /FHIR API/ })).toBeVisible();
  await expect(page.locator('[data-flow="mailhog-connector"].is-active')).toHaveCount(1);
  await expect(page.getByText("SMTP attachment").first()).toBeVisible();
  await expect(page.getByText(/never patient references/i)).toBeVisible();

  await page.getByRole("button", { name: /Identity/ }).click();
  await expect(page.getByRole("heading", { name: "Identity" })).toBeVisible();
  await expect(page.getByText(/Publishes discovery metadata/i)).toBeVisible();
});

test("replays the fixed seed and refreshes pipeline activity", async ({ page }) => {
  let statusRequests = 0;
  const replayedSummary = {
    ...baseSummary,
    demo_controls_enabled: true,
    resource_counts: { ...baseSummary.resource_counts, Patient: 2 },
    recent_ingests: [
      {
        resource_type: "Patient",
        source: "demo-replay",
        ingested_at: "2026-07-16T12:01:00+00:00",
      },
      ...baseSummary.recent_ingests,
    ],
  };
  await page.route("**/status/summary", (route) => {
    statusRequests += 1;
    return route.fulfill({
      contentType: "application/json",
      json:
        statusRequests <= 2 ? { ...baseSummary, demo_controls_enabled: true } : replayedSummary,
    });
  });
  await page.route("**/demo/replay/seed", (route) =>
    route.fulfill({
      contentType: "application/json",
      status: 202,
      json: { status: "accepted", accepted: 3, source: "demo-replay" },
    }),
  );
  await page.goto("/");

  await page.getByRole("button", { name: "Replay FHIR seed" }).click();
  await expect(page.getByRole("status")).toContainText("3 fixed synthetic demo-replay events queued.");
  await expect(page.getByText("Synthetic replay").first()).toBeVisible();
  await expect.poll(() => statusRequests).toBeGreaterThanOrEqual(2);
});

test("shows controls only when the local demo capability is enabled", async ({ page }) => {
  await page.route("**/status/summary", (route) =>
    route.fulfill({ contentType: "application/json", json: baseSummary }),
  );
  await page.goto("/");

  await expect(page.getByRole("button", { name: "Replay FHIR seed" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Send synthetic email" })).toHaveCount(0);
});

test("shows a recoverable error when the status API is unavailable", async ({ page }) => {
  await page.route("**/status/summary", (route) => route.abort("failed"));
  await page.goto("/");

  await expect(page.getByRole("alert")).toContainText("status endpoint is unavailable");
  await expect(page.getByRole("button", { name: "Retry status check" })).toBeVisible();
});
