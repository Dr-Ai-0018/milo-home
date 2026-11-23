import assert from "node:assert/strict";
import {
  run,
  fixture,
  id,
  attemptId,
  response,
  origin,
  values,
  close,
  finish,
} from "./autonomous-ui-runtime.mjs";
import { controls, lifecycle } from "./autonomous-ui-cases.mjs";

try {
  if (values.case === "core") {
    let listReads = 0;
    const items = Array.from({ length: 30 }, (_, i) => ({
      ...response("/api/activities").activities[0],
      id:
        i === 0
          ? id
          : `00000000-0000-0000-0000-${String(i + 100).padStart(12, "0")}`,
      sequence: 30 - i,
      title: `合成活动 ${i + 1}`,
    }));
    await run(
      "return-keeps-pages-and-focus",
      async ({ route, url, json }) => {
        if (url.pathname !== "/api/activities") return false;
        listReads++;
        const older = url.searchParams.has("before");
        await json(route, {
          activities: older ? items.slice(20) : items.slice(0, 20),
          next_before: older ? null : 11,
        });
        return true;
      },
      async (page) => {
        await page.goto(origin + "/#/activities");
        await page.locator(".activity-row-link").nth(19).waitFor();
        await page
          .getByRole("button", { name: "更早的活动", exact: true })
          .click();
        const target = page.locator(".activity-row-link").nth(24);
        await target.waitFor();
        await target.click();
        await page.waitForURL("**/#/activities/*");
        await page.locator(".activities-back-link").click();
        await page.waitForURL("**/#/activities");
        await page.locator(".activities-hero-title").waitFor();
        await page.waitForTimeout(150);
        assert.equal(await page.locator(".activity-row-link").count(), 30);
        assert.equal(listReads, 2, "return must not replace loaded pages");
        assert.equal(
          await page.evaluate(() => document.activeElement?.dataset.activityId),
          items[24].id,
        );
      },
    );

    await run(
      "nested-403-clears-late-private-response",
      async ({ route, url, json }) => {
        if (url.pathname.endsWith("/receipt")) {
          await json(
            route,
            { error: { code: "activity_access_denied", message: "synthetic" } },
            403,
          );
          return true;
        }
        if (url.pathname.endsWith("/files")) {
          await new Promise((r) => setTimeout(r, 120));
          await json(
            route,
            response(`/api/activity-attempts/${attemptId}/files`),
          );
          return true;
        }
        return false;
      },
      async (page) => {
        await page.goto(origin + `/#/activities/${id}`);
        await page.waitForTimeout(450);
        assert.equal(
          await page.locator(".sealed-file-name").count(),
          0,
          "revoked files were rendered",
        );
        assert.equal(
          await page
            .locator(".account-strip-link")
            .filter({ hasText: "手边的事" })
            .count(),
          0,
        );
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

    let failDetail = false;
    await run(
      "detail-503-retains-and-explains",
      async ({ route, url, json }) => {
        if (url.pathname === `/api/activities/${id}` && failDetail) {
          await json(
            route,
            { error: { code: "autonomous_unavailable", message: "synthetic" } },
            503,
          );
          return true;
        }
        return false;
      },
      async (page) => {
        await page.goto(origin + `/#/activities/${id}`);
        await page.locator(".receipt-body").waitFor();
        failDetail = true;
        await page
          .getByRole("button", { name: "重新读取", exact: true })
          .click();
        await page.waitForTimeout(180);
        assert.equal(await page.locator(".receipt-body").count(), 1);
        assert.match(
          await page
            .locator(".activities-page [role=alert]")
            .allTextContents()
            .then((x) => x.join(" ")),
          /暂时|不可用/,
        );
      },
    );

    let fileReads = 0;
    await run(
      "retry-retains-keyboard-focus",
      async ({ route, url, json }) => {
        if (!url.pathname.endsWith("/files")) return false;
        if (++fileReads === 1)
          await json(
            route,
            {
              error: {
                code: "activity_files_unavailable",
                message: "synthetic",
              },
            },
            503,
          );
        else {
          await new Promise((r) => setTimeout(r, 120));
          await json(
            route,
            response(`/api/activity-attempts/${attemptId}/files`),
          );
        }
        return true;
      },
      async (page) => {
        await page.goto(origin + `/#/activities/${id}`);
        const button = page.getByRole("button", {
          name: "重新读取文件列表",
          exact: true,
        });
        await button.focus();
        await button.press("Enter");
        assert.equal(
          await page.evaluate(() => document.activeElement?.tagName),
          "BUTTON",
          "busy retry lost focus",
        );
        await page.locator(".sealed-file-name").first().waitFor();
        assert.notEqual(
          await page.evaluate(() => document.activeElement?.tagName),
          "BODY",
          "successful retry lost focus",
        );
      },
    );
  }
  if (values.case === "controls") await controls();
  if (values.case === "lifecycle") await lifecycle();
} finally {
  await close();
}
finish();
