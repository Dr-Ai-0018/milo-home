import assert from "node:assert/strict";

const identity = (number) =>
  `00000000-0000-4000-8000-${String(number).padStart(12, "0")}`;

export function operation(sequence, phase, observed) {
  return {
    version: 1,
    sequence,
    action_id: identity(
      phase === "before" || phase === "after" ? 900 : sequence,
    ),
    event_id: identity(2),
    run_id: identity(800),
    incident_id: identity(99),
    author: "米洛",
    phase,
    action: phase === "note" ? "observe" : "restart",
    target: {
      kind: "unit",
      name: "synthetic-registered-service-with-a-long-exact-name.service",
      identity: "invocation:synthetic-identity-verified-before-the-operation",
    },
    summary: `[合成处理记录] ${phase}；<script>仍是纯文字</script>`,
    evidence: "合成服务失败已核对。\n独立检查与本次记录对应。",
    authorization: "合成授权：单个已登记服务的有限恢复。",
    rollback: "合成回退：保留原配置与当前证据，不清理历史数据。",
    outcome: {
      before: "planned",
      after: "succeeded",
      waiting: "waiting",
      note: "no_action",
    }[phase],
    recorded_at: observed - (5 - sequence) * 60,
    published_at: observed,
    origin: phase === "after" ? "local_log" : "live",
  };
}

export async function operationResponse(args, state, observed) {
  if (!args.url.pathname.endsWith("/operations")) return false;
  state.reads++;
  if (state.hold) {
    await new Promise((resolve) => {
      state.release = resolve;
    });
  }
  if (state.fail) {
    await args.json(
      args.route,
      { error: { code: "storage_error", message: "synthetic" } },
      503,
    );
  } else {
    const earlier = args.url.searchParams.has("before");
    await args.json(args.route, {
      records: earlier
        ? [operation(2, "waiting", observed), operation(1, "note", observed)]
        : [operation(4, "after", observed), operation(3, "before", observed)],
      next_before: earlier ? null : 3,
      has_more: !earlier,
    });
  }
  return true;
}

export async function verifyOperations(page, state) {
  const section = page.locator(".house-operations");
  await section.locator(".house-operation-entry").nth(1).waitFor();
  assert.equal(await section.locator("script").count(), 0);
  const text = await section.innerText();
  for (const label of [
    "米洛",
    "动手前",
    "动手后",
    "本机日志补录",
    "补录时间",
    "现场事实",
    "处理依据",
    "回退办法",
  ])
    assert.ok(text.includes(label), `missing operation fact: ${label}`);
  assert.equal(await section.locator("time").count(), 2);
  const earlier = page.getByRole("button", {
    name: "读取更早的处理记录",
    exact: true,
  });
  await earlier.focus();
  await page.keyboard.press("Enter");
  await section.locator(".house-operation-entry").nth(3).waitFor();
  assert.equal(
    await page
      .locator("#house-operation-title")
      .evaluate((node) => node === document.activeElement),
    true,
  );
  assert.match(await section.innerText(), /等待决定/);
  assert.match(await section.innerText(), /无需变更/);
  const reference = section.locator("summary").first();
  await reference.focus();
  await page.keyboard.press("Enter");
  assert.equal(
    await reference.evaluate((node) => node.parentElement.open),
    true,
  );
  state.fail = true;
  await section
    .getByRole("button", { name: "重新读取处理记录", exact: true })
    .click();
  await section.locator("[role=alert]").waitFor();
  assert.equal(await section.locator(".house-operation-entry").count(), 4);
  assert.equal(
    await page
      .locator(".house-alert-entry:not(.house-operation-entry)")
      .count(),
    2,
  );
  state.fail = false;
  await section
    .getByRole("button", { name: "重新读取处理记录", exact: true })
    .click();
  await page.waitForFunction(
    () => document.querySelectorAll(".house-operation-entry").length === 2,
  );
  assert.equal(await section.locator("[role=alert]").count(), 0);
}

export async function verifyLateOperationRead(page, state, target) {
  await page.locator(".house-operation-entry").nth(1).waitFor();
  state.hold = true;
  const reload = page.getByRole("button", {
    name: "重新读取处理记录",
    exact: true,
  });
  await reload.click();
  await page.waitForFunction(
    () =>
      document.querySelector(".house-operations")?.getAttribute("aria-busy") ===
      "true",
  );
  // Wait only for our local intercepted request, never for a remote operation.
  for (let count = 0; !state.release && count < 20; count++)
    await page.waitForTimeout(10);
  assert.ok(state.release, "the synthetic read did not reach its route");
  await page.evaluate((id) => {
    location.hash = `/letters/${id}`;
  }, target);
  await page.waitForFunction(
    () => !document.querySelector(".house-operations"),
  );
  state.hold = false;
  state.release();
  await page.waitForTimeout(80);
  assert.equal(await page.locator(".house-operation-entry").count(), 0);
  assert.doesNotMatch(await page.locator("body").innerText(), /合成处理记录/);
}
