import assert from "node:assert/strict";
import {
  run,
  fixture,
  origin,
  close,
  finish,
} from "./autonomous-ui-runtime.mjs";

const conversation = "00000000-0000-4000-8000-000000000002";
const thread = "00000000-0000-0000-0000-000000000099";
const observed = fixture.observed_at;
const alert = (sequence, state, delivery, receipt = null) => ({
  id: `00000000-0000-4000-8000-${String(sequence).padStart(12, "0")}`,
  sequence,
  incident_id: "00000000-0000-4000-8000-000000000099",
  sender: "值守",
  source_id: "host-cpu",
  target_id: "registered-host-with-a-long-readable-synthetic-name",
  condition: "cpu-sustained",
  state,
  observed_at: observed,
  first_seen_at: observed - 300,
  received_at: observed,
  summary: "[合成观察] 持续负载需要留意；正文 <script> 仍是纯文字。",
  delivery_state: delivery,
  receipt,
});

function responses({ route, url, json }) {
  if (url.pathname.endsWith("/conversations")) {
    return json(route, [
      {
        id: conversation,
        thread_id: thread,
        kind: "letter",
        title: "运维提醒",
        is_default: false,
        created_at: observed,
        message_count: 0,
        house_alerts: true,
        pending_count: 0,
        latest_message_at: null,
        latest_message_preview: null,
      },
    ]).then(() => true);
  }
  if (url.pathname === "/api/house-alerts/conversation")
    return json(route, { conversation_id: conversation }).then(() => true);
  if (url.pathname.endsWith("/messages"))
    return json(route, {
      messages: [],
      next_after: 0,
      next_before: null,
      has_more_before: false,
    }).then(() => true);
  if (url.pathname.endsWith("/activity"))
    return json(route, {
      observed_at: observed,
      valid_until: observed + 45,
      response_phase: "resting",
      processing: "idle",
      heartbeat_at: null,
      latest_reply_at: null,
      reply_queue: {
        pending_count: 0,
        available_count: 0,
        reserved_count: 0,
        retry_wait_count: 0,
        blocked_count: 0,
        oldest_pending_at: null,
        retry_after: null,
        clock_invalid: false,
        reason: "nothing_pending",
      },
      reply_service: {
        state: "disabled",
        reason: "explicitly_disabled",
        observed_at: observed,
        valid_until: observed + 45,
      },
      automatic_processing: "unknown",
      automatic_reason: "management_not_configured",
    }).then(() => true);
  return false;
}

try {
  for (const width of [1440, 390, 320]) {
    let reads = 0;
    let fail = false;
    await run(
      `house-alerts-${width}`,
      async (args) => {
        if (args.url.pathname.endsWith("/alerts")) {
          reads++;
          if (fail) {
            await args.json(
              args.route,
              { error: { code: "storage_error", message: "synthetic" } },
              503,
            );
          } else {
            const older = args.url.searchParams.has("before");
            await args.json(args.route, {
              events: older
                ? [alert(1, "unknown", "blocked")]
                : [
                    alert(
                      3,
                      "normal",
                      "completed",
                      "[合成回执] 我收下了，尚未执行任何处置。",
                    ),
                    alert(2, "critical", "pending"),
                  ],
              next_before: older ? null : 2,
              has_more: !older,
              wake_enabled: false,
            });
          }
          return true;
        }
        return responses(args);
      },
      async (page) => {
        await page.goto(origin + `/#/letters/${conversation}`);
        await page.locator(".house-alert-entry").nth(1).waitFor();
        assert.equal(
          await page.locator(".house-alert-entry script").count(),
          0,
        );
        assert.match(
          await page.locator(".house-alerts").innerText(),
          /值守|尚未开启唤醒/,
        );
        assert.match(
          await page.locator(".pending-line").innerText(),
          /值守观察与米洛回执/,
        );
        const older = page.getByRole("button", {
          name: "读取更早的提醒",
          exact: true,
        });
        await older.focus();
        await page.keyboard.press("Enter");
        await page.locator(".house-alert-entry").nth(2).waitFor();
        assert.equal(
          await page
            .locator("#house-alert-title")
            .evaluate((node) => node === document.activeElement),
          true,
        );
        fail = true;
        await page.locator(".house-alerts-heading button").click();
        await page.locator(".house-alerts [role=alert]").waitFor();
        assert.equal(await page.locator(".house-alert-entry").count(), 3);
        fail = false;
        await page.locator(".house-alerts-heading button").click();
        await page.locator(".house-alert-entry").nth(1).waitFor();
        await page.waitForFunction(
          () => document.querySelectorAll(".house-alert-entry").length === 2,
        );
        assert.equal(
          await page.locator(".private-gate > .connection-problem").count(),
          0,
          "recovered alert read leaked a stale global error",
        );
        assert.equal(
          await page.evaluate(
            () => document.documentElement.scrollWidth > innerWidth,
          ),
          false,
        );
        const before = reads;
        const session = await page.context().newCDPSession(page);
        await session.send("Performance.enable");
        const start = await session.send("Performance.getMetrics");
        await page.waitForTimeout(250);
        const end = await session.send("Performance.getMetrics");
        const duration = (metrics) =>
          metrics.metrics.find((m) => m.name === "TaskDuration").value;
        assert.ok(
          duration(end) - duration(start) < 0.12,
          "idle tasks did not settle",
        );
        assert.equal(reads, before, "idle alert history must not poll");
        await session.detach();
        await page.getByRole("link", { name: "← 所有信", exact: true }).click();
        await page.locator(".letter-envelope").waitFor();
        assert.match(
          await page.locator(".envelope-meta").innerText(),
          /值守观察与米洛回执/,
        );
        assert.doesNotMatch(
          await page.locator(".envelope-meta").innerText(),
          /还空着/,
        );
        await page.locator(".letter-envelope").click();
        await page.locator(".house-alert-entry").nth(1).waitFor();
      },
      { viewport: { width, height: 844 }, reducedMotion: "reduce", shot: true },
    );
  }
} finally {
  await close();
  finish();
}
