import { chromium } from "playwright-core";
import fs from "node:fs";
import path from "node:path";

const BASE = process.env.E2E_BASE_URL || "http://127.0.0.1:5173";
const CHROME =
  process.env.E2E_CHROME_PATH ||
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const OUT = process.env.E2E_OUTPUT_DIR || path.resolve("artifacts");
const SHOTS = path.join(OUT, "shots");
const seed = JSON.parse(process.env.E2E_SEED || "{}");

function log(...args) {
  console.log(...args);
}

function requireSeed() {
  const required = [
    "engineer_email",
    "engineer_password",
    "engineer_name",
    "target_title",
    "page_title",
    "resolved_title",
    "duplicate_canonical_title",
    "breach_title",
  ];

  for (const key of required) {
    if (!seed[key]) {
      throw new Error(
        `Missing ${key}. Export the JSON printed by e2e_seed.py as E2E_SEED.`,
      );
    }
  }
}

(async () => {
  requireSeed();
  fs.mkdirSync(SHOTS, { recursive: true });

  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: process.env.E2E_HEADLESS !== "false",
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1100 },
  });
  const page = await context.newPage();

  const problems = [];
  page.on("pageerror", (error) => {
    problems.push(`pageerror: ${error.message}`);
  });
  page.on("console", (message) => {
    if (message.type() === "error") {
      problems.push(`console: ${message.text()}`);
    }
  });
  page.on("requestfailed", (request) => {
    problems.push(
      `requestfailed: ${request.url()} `
      + `${request.failure()?.errorText || ""}`,
    );
  });

  const shot = (name) =>
    page.screenshot({
      path: path.join(SHOTS, `${name}.png`),
      fullPage: true,
    });
  const wait = (text, timeout = 30000) =>
    page
      .getByText(text, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout });
  const button = (name) => page.getByRole("button", { name });

  try {
    await page.goto(BASE, { waitUntil: "networkidle" });
    await wait("Sign in");
    await page.fill("#email", seed.engineer_email);
    await page.fill("#password", seed.engineer_password);
    await button("Sign in").click();
    await wait("Incident operations");

    // Notifications
    const badge = page.locator(".notification-badge");
    await badge.waitFor({ state: "visible", timeout: 20000 });
    const initialUnread = Number.parseInt(
      (await badge.innerText()).trim(),
      10,
    );

    if (!Number.isInteger(initialUnread) || initialUnread < 2) {
      throw new Error(
        `expected at least 2 unread notifications, saw ${initialUnread}`,
      );
    }

    await page.locator(".notification-button").click();
    await page.locator(".notification-panel").waitFor({ state: "visible" });
    await page.locator(".notification-item.unread").first().click();
    await page.locator(".notification-panel").waitFor({ state: "hidden" });
    await page
      .locator(".detail-panel")
      .getByText(seed.target_title, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 20000 });
    await badge.waitFor({ state: "visible" });
    const afterUnread = Number.parseInt(
      (await badge.innerText()).trim(),
      10,
    );

    if (afterUnread !== initialUnread - 1) {
      throw new Error(
        `unread badge did not decrement: ${initialUnread} -> ${afterUnread}`,
      );
    }

    await page.locator(".notification-button").click();
    await page.locator(".notification-panel").waitFor({ state: "visible" });
    await button("Mark all read").click();
    await badge.waitFor({ state: "hidden", timeout: 20000 });
    log("PASS notifications: unread count, read, and bulk read");

    // Server-side pagination
    await button("Engineer workspace").click();
    await wait("Review queue");
    const search = page.getByLabel("Search incidents");
    await search.fill(seed.page_title);
    await wait("Page 1 of 2");
    const firstPageRows = await page
      .locator(".incident-table-wrap tbody tr")
      .count();

    if (firstPageRows !== 8) {
      throw new Error(`expected 8 rows on page 1, saw ${firstPageRows}`);
    }

    await button("Next").click();
    await wait("Page 2 of 2");
    // The page label updates from state before the new rows repaint, so wait
    // for page-2 content instead of counting stale rows.
    await page
      .locator(".incident-table-wrap tbody tr", {
        hasText: "E2E page incident 09",
      })
      .first()
      .waitFor({ state: "visible", timeout: 20000 });
    const secondPageRows = await page
      .locator(".incident-table-wrap tbody tr")
      .count();

    if (secondPageRows !== 2) {
      throw new Error(`expected 2 rows on page 2, saw ${secondPageRows}`);
    }

    log("PASS pagination: server-side page slices and total count");

    // Assignment + comments
    await search.fill(seed.target_title);
    await wait(seed.target_title);
    await page
      .locator(".incident-table-wrap tbody tr", {
        hasText: seed.target_title,
      })
      .click();
    await wait("Timeline notes");

    const assignee = page.getByLabel("Assign incident");
    await assignee.waitFor({ state: "visible" });
    await assignee.selectOption(seed.engineer_id);
    await page.waitForFunction(
      (value) => {
        const select = document.querySelector(".assignee-select");
        return select && select.value === value;
      },
      seed.engineer_id,
    );
    log("PASS assignment: engineer assigned from the detail panel");

    await page
      .locator("#incident_comment")
      .fill("E2E note: rollback confirmed and checkout recovered.");
    await button("Add note").click();
    await wait("E2E note: rollback confirmed");
    log("PASS comments: note saved to the incident timeline");

    // Briefing history
    const historyCount = page.locator(".briefing-history h4 span");
    await historyCount.waitFor({ state: "visible" });
    if ((await historyCount.innerText()).trim() !== "2") {
      throw new Error(
        `expected 2 seeded briefings, saw ${await historyCount.innerText()}`,
      );
    }
    log("PASS briefing history: saved snapshots render");

    // Duplicate detection + merge
    await search.fill(seed.duplicate_canonical_title);
    await wait(seed.duplicate_canonical_title);
    await page
      .locator(".incident-table-wrap tbody tr", {
        hasText: seed.duplicate_canonical_title,
      })
      .first()
      .click();
    await wait("Possible duplicates");
    await page
      .locator(".duplicates-section")
      .getByText(seed.duplicate_canonical_title, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 30000 });
    await button("Merge duplicate").first().click();
    await wait("Duplicate resolved and linked to this incident.");
    log("PASS deduplication: candidate detected and merged");

    // PIR generation (live Gemini)
    await search.fill(seed.resolved_title);
    await wait(seed.resolved_title);
    await page
      .locator(".incident-table-wrap tbody tr", {
        hasText: seed.resolved_title,
      })
      .first()
      .click();
    await wait("Post-incident review");

    // Generation calls live Gemini. The backend retries transient provider
    // errors, but a sustained 503 or model overload should not fail the run
    // on the first try, so allow one re-click when the UI shows an error.
    const pirButton = button("Generate post-incident review");
    const pirHistory = page.locator(".pir-history");
    const pirError = page.locator(".pir-section .error-message");

    await pirButton.click();

    for (let attempt = 1; attempt <= 2; attempt += 1) {
      const historyReady = pirHistory
        .waitFor({ state: "visible", timeout: 150000 })
        .then(() => "history")
        .catch(() => null);
      const errorShown = pirError
        .waitFor({ state: "visible", timeout: 150000 })
        .then(() => "error")
        .catch(() => null);
      const outcome = await Promise.race([historyReady, errorShown]);

      if (outcome === "history") {
        break;
      }

      if (attempt === 2) {
        throw new Error(
          `Post-incident review did not generate (${outcome || "timeout"}).`,
        );
      }

      log(`RETRY PIR: generation ${outcome || "timed out"}, retrying once`);

      if (!(await pirButton.isEnabled().catch(() => false))) {
        // The request is still in flight; give it one long final wait.
        await pirHistory.waitFor({ state: "visible", timeout: 180000 });
        break;
      }

      await pirButton.click();
    }

    await shot("21-post-incident-review");
    log("PASS PIR: generated and persisted from the resolved incident");

    // SLO burn + on-call
    await wait("SLO burn rate and on-call");
    await page
      .locator(".burn-table")
      .getByText(seed.service_name, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 20000 });

    const start = new Date(Date.now() - 60 * 60 * 1000);
    const end = new Date(Date.now() + 60 * 60 * 1000);
    const toLocalInput = (date) => {
      const offset = date.getTimezoneOffset() * 60000;
      return new Date(date.getTime() - offset)
        .toISOString()
        .slice(0, 16);
    };

    await page.locator("#oncall_service").fill(seed.service_name);
    await page
      .locator("#oncall_engineer")
      .selectOption(seed.engineer_id);
    await page.locator("#oncall_start").fill(toLocalInput(start));
    await page.locator("#oncall_end").fill(toLocalInput(end));
    await button("Add on-call window").click();
    await page
      .locator(".oncall-list")
      .getByText(seed.service_name, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 20000 });
    await page
      .locator(".burn-table")
      .getByText(seed.engineer_name, { exact: false })
      .first()
      .waitFor({ state: "visible", timeout: 20000 });
    await shot("22-reliability");
    log("PASS reliability: SLO burn table and on-call schedule");

    fs.writeFileSync(
      path.join(OUT, "e2e-result.json"),
      JSON.stringify({ ok: true, problems }, null, 2),
    );

    log(
      problems.length > 0
        ? `BROWSER_PROBLEMS= ${JSON.stringify(problems, null, 2)}`
        : "BROWSER_PROBLEMS= none",
    );
  } catch (error) {
    await shot("e2e-failure").catch(() => {});
    fs.writeFileSync(
      path.join(OUT, "e2e-result.json"),
      JSON.stringify(
        { ok: false, error: error.stack, url: page.url(), problems },
        null,
        2,
      ),
    );
    console.error("E2E_FAILED:", error.message);
    console.error("URL:", page.url());
    console.error("PROBLEMS:", JSON.stringify(problems, null, 2));
    process.exitCode = 1;
  } finally {
    await browser.close();
  }
})();
