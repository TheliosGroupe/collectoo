import { defineConfig, devices } from "@playwright/test";

const port = Number(process.env.WEB_PORT ?? 3100);

/**
 * M2c-6b-3a-2 (plan m2c-6b-3 §3.7): `switch-on.spec.ts` turns the cancellation after download on for its own run, on
 * the local stack only. It is never run by the desktop and mobile projects; its one project runs after both, as one
 * serial test (never two flips at once), which opens a desktop and a mobile context itself and saves its screenshots
 * under the desktop and mobile names.
 */
const SWITCH_ON = /switch-on\.spec\.ts$/;
/**
 * M3b-1 follow-up: `worker-steps.spec.ts` holds the worker before each of its steps, and the worker runs every queue in
 * turn: a held step holds the other specs' jobs too. So its one project runs after them, alone, and opens a desktop and a
 * mobile context itself.
 */
const WORKER_STEPS = /worker-steps\.spec\.ts$/;

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? "github" : "list",
  // A failed test keeps its screenshot beside its page snapshot (test-results/; uploaded by CI on failure). The browser
  // reads and writes as a user in France (M3b-2 review round 1, UI-10): French locale, Paris time zone, and date fields
  // shown jj/mm/aaaa. `locale` alone leaves them mm/dd/yyyy: Chromium draws them in its own language, which it takes
  // from LANGUAGE, and only the full build (channel "chromium", installed beside the headless shell by `playwright
  // install chromium`) carries the French words. file-calculation-b2c.spec.ts checks the field reads Jour, Mois, Année.
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    trace: "off",
    screenshot: "only-on-failure",
    locale: "fr-FR",
    timezoneId: "Europe/Paris",
    channel: "chromium",
    launchOptions: { env: { ...process.env, LANGUAGE: "fr" } },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] }, testIgnore: [SWITCH_ON, WORKER_STEPS] },
    { name: "mobile", use: { ...devices["Pixel 7"] }, testIgnore: [SWITCH_ON, WORKER_STEPS] },
    { name: "switch-on", use: { ...devices["Desktop Chrome"] }, testMatch: SWITCH_ON, dependencies: ["desktop", "mobile"] },
    { name: "worker-steps", use: { ...devices["Desktop Chrome"] }, testMatch: WORKER_STEPS, dependencies: ["switch-on"] },
  ],
  webServer: {
    command: `npm run start -- --port ${port}`,
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
