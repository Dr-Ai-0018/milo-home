import assert from "node:assert/strict";
import {
  run,
  fixture,
  id,
  attemptId,
  origin,
  response,
  values,
  close,
  finish,
} from "./autonomous-ui-runtime.mjs";

const running = fixture.scenarios.find((item) => item.name === "running");
const packet = (path) =>
  structuredClone(running.responses.find((item) => item.path === path).body);
const other = "00000000-0000-0000-0000-000000000032";

try {
  if (!values.filter || values.filter.includes("replacement")) {
    for (const view of ["overview", "detail"]) {
      let replaced = false;
      const current = packet(`/api/activity-attempts/${attemptId}`);
      const next = { ...current, id: other, sequence: current.sequence + 1 };
      await run(
        `${view}-replacement-discards-old-confirmation`,
        async ({ route, url, json }) => {
          if (url.pathname === "/api/activities/overview") {
            const body = packet(url.pathname);
            body.current_attempt = replaced ? next : current;
            await json(route, body);
            return true;
          }
          if (url.pathname.endsWith("/attempts")) {
            await json(route, { attempts: [current, next], next_before: null });
            return true;
          }
          if (url.pathname === `/api/activity-attempts/${attemptId}`) {
            await json(route, current);
            return true;
          }
          if (url.pathname.startsWith(`/api/activity-attempts/${other}`)) {
            const body = url.pathname.endsWith(other)
              ? next
              : response(url.pathname.replace(other, attemptId));
            if (body.attempt_id) body.attempt_id = other;
            await json(route, body);
            return true;
          }
          return false;
        },
        async (page) => {
          await page.goto(
            origin +
              (view === "overview" ? "/#/activities" : `/#/activities/${id}`),
          );
          await page
            .getByRole("button", { name: "停下这一次", exact: true })
            .click();
          await page.locator(".attempt-stop-confirm").waitFor();
          if (view === "overview") {
            replaced = true;
            await page
              .getByRole("button", { name: "再看一眼", exact: true })
              .click();
          } else {
            await page.locator(".attempt-history-btn").nth(1).click();
          }
          await page.waitForTimeout(180);
          assert.equal(
            await page.locator(".attempt-stop-confirm").count(),
            0,
            "confirmation for an earlier attempt must not authorize another attempt",
          );
        },
        { scenarioName: "running" },
      );
    }
  }
  if (!values.filter || values.filter.includes("narrow")) {
    for (const width of [1440, 390, 320]) {
      for (const view of width === 1440
        ? ["overview"]
        : ["overview", "detail"]) {
        let stopRequests = 0;
        await run(
          `${width === 1440 ? "desktop" : "narrow"}-confirm-${view}-${width}`,
          async ({ route, url }) => {
            if (!url.pathname.endsWith("/stop")) return false;
            stopRequests++;
            await route.abort();
            return true;
          },
          async (page) => {
            await page.goto(
              origin +
                (view === "overview" ? "/#/activities" : `/#/activities/${id}`),
            );
            const ask = page.getByRole("button", {
              name: "停下这一次",
              exact: true,
            });
            await ask.focus();
            await ask.press("Enter");
            const cancel = page.getByRole("button", {
              name: "先不停",
              exact: true,
            });
            await cancel.waitFor();
            assert.equal(
              await cancel.evaluate((el) => el === document.activeElement),
              true,
            );
            await cancel.press("Enter");
            assert.equal(
              await ask.evaluate((el) => el === document.activeElement),
              true,
            );
            await ask.press("Enter");
            await page.locator(".attempt-stop-confirm").waitFor();
            assert.equal(stopRequests, 0);
            assert.equal(
              await page.evaluate(
                () => document.documentElement.scrollWidth > innerWidth,
              ),
              false,
            );
          },
          {
            scenarioName: "running",
            viewport: { width, height: 844 },
            reducedMotion: "reduce",
            shot: true,
          },
        );
      }
    }
  }
} finally {
  await close();
}
finish();
