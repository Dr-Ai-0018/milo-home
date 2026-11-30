import assert from "node:assert/strict";
import {
  run,
  fixture,
  id,
  attemptId,
  response,
  origin,
} from "./autonomous-ui-runtime.mjs";

const packet = (name, path) =>
  structuredClone(
    fixture.scenarios
      .find((s) => s.name === name)
      .responses.find((r) => r.method === "GET" && r.path === path).body,
  );

export async function controls() {
  const calls = [];
  let revision = 1;
  await run(
    "pause-lost-response-keeps-original-key-and-newer-policy",
    async ({ route, req, url, json }) => {
      if (url.pathname === "/api/activities/overview") {
        const body = packet("enabled_without_opportunity", url.pathname);
        body.policy.revision = revision;
        await json(route, body);
        return true;
      }
      if (url.pathname !== "/api/activities/control") return false;
      calls.push({
        body: req.postDataJSON(),
        key: req.headers()["idempotency-key"],
      });
      if (calls.length === 1) {
        revision = 5; // The first pause saved; another explicit change subsequently restored starts.
        await route.abort("failed");
      } else {
        await json(route, {
          operation_id: "00000000-0000-0000-0000-000000000077",
          action: "pause",
          policy_revision: 2,
          starts_paused: true,
          applied_at: fixture.observed_at,
        });
      }
      return true;
    },
    async (page) => {
      await page.goto(origin + "/#/activities");
      await page.locator(".policy-pause-btn").click();
      await page
        .getByRole("button", { name: "核对上次暂停请求", exact: true })
        .waitFor();
      await page.getByRole("button", { name: "再看一眼", exact: true }).click();
      await page
        .getByRole("button", { name: "核对上次暂停请求", exact: true })
        .click();
      await page
        .getByRole("button", { name: "暂停以后的安排", exact: true })
        .waitFor();
      assert.equal(calls.length, 2);
      assert.deepEqual(calls[0], calls[1]);
      assert.equal(calls[1].body.expected_revision, 1);
      assert.match(
        await page.locator(".policy-control").locator("..").innerText(),
        /此前.*请求已核对/,
      );
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
    },
    {
      scenarioName: "enabled_without_opportunity",
      viewport: { width: 1440, height: 900 },
      shot: true,
    },
  );

  const stops = [];
  const attempt = packet("running", `/api/activity-attempts/${attemptId}`);
  const originalRevision = attempt.revision;
  await run(
    "stop-lost-202-200-keeps-key-without-forging-cancelled",
    async ({ route, req, url, json }) => {
      if (url.pathname.endsWith("/attempts")) {
        await json(route, { attempts: [attempt], next_before: null });
        return true;
      }
      if (url.pathname === `/api/activity-attempts/${attemptId}`) {
        await json(route, attempt);
        return true;
      }
      if (!url.pathname.endsWith("/stop")) return false;
      stops.push({
        body: req.postDataJSON(),
        key: req.headers()["idempotency-key"],
      });
      attempt.revision++;
      if (stops.length === 1) {
        attempt.state = "stopping";
        await route.abort("failed");
      } else {
        const confirmed = stops.length === 3;
        if (confirmed) {
          attempt.state = "completed";
          attempt.ended_at = fixture.observed_at;
        }
        await json(
          route,
          {
            operation_id: "00000000-0000-0000-0000-000000000078",
            attempt_id: attemptId,
            state: confirmed ? "confirmed" : "requested",
            requested_at: fixture.observed_at,
            confirmed_at: confirmed ? fixture.observed_at : null,
          },
          confirmed ? 200 : 202,
        );
      }
      return true;
    },
    async (page) => {
      await page.goto(origin + `/#/activities/${id}`);
      await page
        .getByRole("button", { name: "停下这一次", exact: true })
        .click();
      await page
        .getByRole("button", { name: "先不停", exact: true })
        .click();
      assert.equal(stops.length, 0, "cancelling inline stop confirm must not post");
      await page
        .getByRole("button", { name: "停下这一次", exact: true })
        .click();
      await page
        .getByRole("button", { name: "确定停下", exact: true })
        .click();
      await page
        .getByRole("button", { name: "核对停止请求", exact: true })
        .waitFor();
      await page.getByRole("button", { name: "重新读取", exact: true }).click();
      await page
        .getByRole("button", { name: "核对停止请求", exact: true })
        .click();
      await page
        .locator(".attempt-inline-note")
        .filter({ hasText: "尚未当作已结束" })
        .waitFor();
      await page
        .getByRole("button", { name: "核对停止请求", exact: true })
        .click();
      await page
        .locator(".attempt-state-label")
        .filter({ hasText: "这一轮结束了" })
        .waitFor();
      assert.equal(stops.length, 3);
      assert.ok(
        stops.every(
          (call) =>
            call.key === stops[0].key &&
            call.body.expected_revision === originalRevision,
        ),
      );
      assert.notEqual(
        await page.evaluate(() => document.activeElement.tagName),
        "BODY",
      );
      assert.equal(await page.locator(".attempt-stop-btn").count(), 0);
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
    },
    {
      scenarioName: "running",
      viewport: { width: 320, height: 568 },
      reducedMotion: "reduce",
      shot: true,
    },
  );
}

export async function lifecycle() {
  let reads = 0;
  await run(
    "independent-expiry-does-not-poll-or-drop-live-attempt",
    async ({ route, url, json }) => {
      if (url.pathname !== "/api/activities/overview") return false;
      reads++;
      const body = packet("running", url.pathname);
      body.expires_at = fixture.observed_at + 1;
      body.service.expires_at = fixture.observed_at + 1;
      body.current_attempt.expires_at = fixture.observed_at + 30;
      await json(route, body);
      return true;
    },
    async (page) => {
      await page.goto(origin + "/#/activities");
      await page.locator(".attempt-stop-btn").waitFor();
      await page.waitForTimeout(1200);
      assert.match(
        await page.locator(".activities-hero-title").innerText(),
        /过有效期/,
      );
      assert.equal(await page.locator(".attempt-stop-btn").count(), 1);
      assert.equal(reads, 1);
    },
    { scenarioName: "running" },
  );

  const other = "00000000-0000-0000-0000-000000000032";
  let receiptReads = 0;
  await run(
    "switch-A-B-A-rejects-old-channel-response",
    async ({ route, url, json }) => {
      if (url.pathname.endsWith("/attempts")) {
        const item = response(`/api/activity-attempts/${attemptId}`);
        await json(route, {
          attempts: [item, { ...item, id: other, sequence: 2 }],
          next_before: null,
        });
        return true;
      }
      if (url.pathname.startsWith(`/api/activity-attempts/${other}`)) {
        const source = url.pathname.replace(other, attemptId);
        const body = response(source);
        if (body.id === attemptId) body.id = other;
        if (body.attempt_id === attemptId) body.attempt_id = other;
        await json(route, body);
        return true;
      }
      if (url.pathname.endsWith(`/${attemptId}/receipt`)) {
        const number = ++receiptReads;
        const body = response(url.pathname);
        body.text = number === 1 ? "不得回填的旧回执" : "现在选中的回执";
        if (number === 1) await new Promise((r) => setTimeout(r, 400));
        await json(route, body);
        return true;
      }
      return false;
    },
    async (page) => {
      await page.goto(origin + `/#/activities/${id}`);
      await page.locator(".attempt-history-btn").nth(1).waitFor();
      await page.waitForTimeout(60);
      await page.locator(".attempt-history-btn").nth(1).click();
      await page.locator(".attempt-history-btn").first().click();
      await page
        .locator(".receipt-body")
        .filter({ hasText: "现在选中的回执" })
        .waitFor();
      await page.waitForTimeout(450);
      assert.equal(
        await page.locator(".receipt-body").innerText(),
        "现在选中的回执",
      );
    },
  );

  let denied = false;
  await run(
    "auth-revocation-clears-only-activity-state",
    async ({ route, url, json }) => {
      if (url.pathname !== "/api/auth/me" || !denied) return false;
      const body = response(url.pathname);
      body.activity_access.state = "denied";
      await json(route, body);
      return true;
    },
    async (page) => {
      await page.goto(origin + `/#/activities/${id}`);
      await page.locator(".sealed-file-name").first().waitFor();
      denied = true;
      await page.getByRole("button", { name: "重新读取", exact: true }).click();
      await page.waitForTimeout(150);
      assert.equal(await page.locator(".sealed-file-name").count(), 0);
      assert.match(
        await page.locator(".activities-page").innerText(),
        /没有查看/,
      );
      assert.equal(
        await page
          .getByRole("button", { name: "退出登录", exact: true })
          .count(),
        1,
      );
    },
  );

  await run(
    "warm-layout-390",
    async () => false,
    async (page) => {
      await page.goto(origin + `/#/activities/${id}`);
      await page.locator(".sealed-file-name").first().waitFor();
      assert.equal(
        await page.evaluate(
          () => document.documentElement.scrollWidth > innerWidth,
        ),
        false,
      );
      assert.equal(
        await page
          .locator(".site-nav")
          .evaluate((el) => getComputedStyle(el).columnGap),
        "16px",
      );
    },
    { shot: true },
  );
}
