import assert from "node:assert/strict";
import {
  operationResponse,
  verifyOperations,
  verifyLateOperationRead,
} from "./house-operations-ui-cases.mjs";
import {
  run,
  fixture,
  origin,
  close,
  finish,
} from "./autonomous-ui-runtime.mjs";

const conversation = "00000000-0000-4000-8000-000000000002";
const ordinaryConversation = "00000000-0000-4000-8000-000000000003";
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
      {
        id: ordinaryConversation,
        thread_id: thread,
        kind: "letter",
        title: "合成普通书信",
        is_default: false,
        created_at: observed,
        message_count: 0,
        house_alerts: false,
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
    const operations = { reads: 0, fail: false };
    await run(
      `house-alerts-${width}`,
      async (args) => {
        if (await operationResponse(args, operations, observed)) return true;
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
        await page
          .locator(".house-alert-entry:not(.house-operation-entry)")
          .nth(1)
          .waitFor();
        await verifyOperations(page, operations);
        assert.match(
          await page
            .locator(".house-alerts:not(.house-operations)")
            .innerText(),
          /恢复情况已留记录，不再等待唤醒/,
        );
        assert.equal(
          await page.locator(".house-alert-entry script").count(),
          0,
        );
        assert.match(
          await page
            .locator(".house-alerts:not(.house-operations)")
            .innerText(),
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
        await page
          .locator(".house-alert-entry:not(.house-operation-entry)")
          .nth(2)
          .waitFor();
        assert.equal(
          await page
            .locator("#house-alert-title")
            .evaluate((node) => node === document.activeElement),
          true,
        );
        fail = true;
        await page
          .locator(
            ".house-alerts:not(.house-operations) .house-alerts-heading button",
          )
          .click();
        await page
          .locator(".house-alerts:not(.house-operations) [role=alert]")
          .waitFor();
        assert.equal(
          await page
            .locator(".house-alert-entry:not(.house-operation-entry)")
            .count(),
          3,
        );
        fail = false;
        await page
          .locator(
            ".house-alerts:not(.house-operations) .house-alerts-heading button",
          )
          .click();
        await page
          .locator(".house-alert-entry:not(.house-operation-entry)")
          .nth(1)
          .waitFor();
        await page.waitForFunction(
          () =>
            document.querySelectorAll(
              ".house-alert-entry:not(.house-operation-entry)",
            ).length === 2,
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
        const operationsBefore = operations.reads;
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
        assert.equal(
          operations.reads,
          operationsBefore,
          "idle operation records must not poll",
        );
        await session.detach();
        await page.getByRole("link", { name: "← 所有信", exact: true }).click();
        await page.locator(".letter-envelope").first().waitFor();
        assert.match(
          await page.locator(".envelope-meta").first().innerText(),
          /值守观察与米洛回执/,
        );
        assert.doesNotMatch(
          await page.locator(".envelope-meta").first().innerText(),
          /还空着/,
        );
        await page.locator(".letter-envelope").first().click();
        await page.locator(".house-alert-entry").nth(1).waitFor();
        await verifyLateOperationRead(page, operations, ordinaryConversation);
        await page.evaluate((id) => {
          location.hash = `/letters/${id}`;
        }, conversation);
        await page.locator(".house-operation-entry").nth(1).waitFor();
      },
      { viewport: { width, height: 844 }, reducedMotion: "reduce", shot: true },
    );
  }
  const operations = { reads: 0, fail: false };
  await run(
    "house-operations-identity-reset",
    async (args) => {
      if (await operationResponse(args, operations, observed)) return true;
      if (args.url.pathname === "/api/auth/logout") {
        await args.route.fulfill({ status: 204 });
        return true;
      }
      if (args.url.pathname.endsWith("/alerts")) {
        await args.json(args.route, {
          events: [],
          next_before: null,
          has_more: false,
          wake_enabled: true,
        });
        return true;
      }
      return responses(args);
    },
    async (page) => {
      await page.goto(origin + `/#/letters/${conversation}`);
      await page.locator(".house-operation-entry").nth(1).waitFor();
      operations.hold = true;
      await page
        .getByRole("button", { name: "重新读取处理记录", exact: true })
        .click();
      for (let count = 0; !operations.release && count < 20; count++)
        await page.waitForTimeout(10);
      assert.ok(operations.release);
      await page.getByRole("button", { name: "退出登录", exact: true }).click();
      await page.waitForFunction(
        () => !document.querySelector(".house-operations"),
      );
      operations.release();
      await page.waitForTimeout(80);
      assert.equal(await page.locator(".house-operation-entry").count(), 0);
      assert.doesNotMatch(
        await page.locator("body").innerText(),
        /合成处理记录/,
      );
    },
    { viewport: { width: 390, height: 844 }, reducedMotion: "reduce" },
  );
} finally {
  await close();
  finish();
}
