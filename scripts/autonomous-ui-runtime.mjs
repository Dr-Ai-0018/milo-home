import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { parseArgs } from "node:util";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { values } = parseArgs({
  options: {
    playwright: { type: "string" },
    chromium: { type: "string" },
    out: { type: "string" },
    case: { type: "string", default: "core" },
    filter: { type: "string" },
    dist: { type: "string" },
  },
});
if (
  !values.playwright ||
  !values.chromium ||
  !values.out ||
  !["core", "controls", "lifecycle"].includes(values.case)
) {
  throw new Error(
    "Use --playwright MODULE_PATH --chromium EXECUTABLE --out NEW_DIRECTORY --case core|controls|lifecycle",
  );
}
const { chromium } = require(path.resolve(values.playwright));
const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dist = path.resolve(values.dist || `${repo}/frontend/dist`);
assert.ok(
  fs.existsSync(path.join(dist, "index.html")),
  "A complete selected frontend build is required",
);
const output = path.resolve(values.out);
fs.mkdirSync(output, { mode: 0o700 });
const fixture = JSON.parse(
  fs.readFileSync(`${repo}/examples/autonomous-activities.json`),
);
const id = fixture.ids.activity;
const attemptId = fixture.ids.attempt;
const scenario = fixture.scenarios.find(
  (s) => s.name === "private_files_and_draft",
);
const response = (p) =>
  structuredClone(
    scenario.responses.find((r) => r.path === p && r.method === "GET").body,
  );
const mime = {
  ".html": "text/html",
  ".js": "text/javascript",
  ".css": "text/css",
  ".woff2": "font/woff2",
  ".svg": "image/svg+xml",
};
const server = http.createServer((req, res) => {
  const file = path.resolve(
    dist,
    "." + (req.url === "/" ? "/index.html" : req.url.split("?")[0]),
  );
  if (
    !file.startsWith(dist + "/") ||
    !fs.existsSync(file) ||
    fs.statSync(file).isDirectory()
  ) {
    res.writeHead(404).end();
    return;
  }
  res.writeHead(200, {
    "Content-Type": mime[path.extname(file)] || "application/octet-stream",
  });
  fs.createReadStream(file).pipe(res);
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
const browser = await chromium.launch({
  executablePath: values.chromium,
  args: ["--no-sandbox", "--no-proxy-server"],
});
const results = [];

async function run(name, extra, check, options = {}) {
  if (values.filter && !name.includes(values.filter)) return;
  const {
    scenarioName = "private_files_and_draft",
    shot = false,
    ...browserOptions
  } = options;
  const selected = fixture.scenarios.find((s) => s.name === scenarioName);
  const context = await browser.newContext({
    viewport: { width: 390, height: 844 },
    ...browserOptions,
  });
  const page = await context.newPage();
  page.setDefaultTimeout(3500);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (message) => {
    if (
      message.type() === "error" &&
      !message.text().startsWith("Failed to load resource:")
    ) {
      errors.push(message.text());
    }
  });
  await page.addInitScript((now) => {
    const started = Date.now(),
      real = Date.now.bind(Date);
    Date.now = () => now + real() - started;
  }, fixture.observed_at * 1000);
  const json = (route, body, status = 200) =>
    route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  await page.route("**/api/**", async (route) => {
    const req = route.request(),
      url = new URL(req.url());
    if (await extra({ route, req, url, json })) return;
    if (url.pathname === "/api/threads")
      return json(route, [
        {
          id: "00000000-0000-0000-0000-000000000099",
          created_at: fixture.observed_at,
        },
      ]);
    if (/\/(conversations|runs)$/.test(url.pathname)) return json(route, []);
    const match = selected.responses.find(
      (r) => r.path === url.pathname && r.method === req.method(),
    );
    if (match) return json(route, match.body, match.status);
    return json(
      route,
      { error: { code: "not_found", message: "synthetic" } },
      404,
    );
  });
  try {
    await check(page);
    assert.equal(
      await page.evaluate(
        () =>
          Object.keys(localStorage).length + Object.keys(sessionStorage).length,
      ),
      0,
    );
    assert.equal(errors.length, 0, errors.join(";"));
    if (shot)
      await page.screenshot({
        path: path.join(output, name + ".png"),
        fullPage: true,
      });
    results.push({ name, passed: true });
  } catch (e) {
    results.push({ name, passed: false, error: e.message });
  } finally {
    await context.close();
  }
}

export async function close() {
  await browser.close();
  await new Promise((resolve) => server.close(resolve));
}

export function finish() {
  console.log(JSON.stringify(results, null, 2));
  fs.writeFileSync(
    path.join(output, "results.json"),
    JSON.stringify(results, null, 2) + "\n",
    { mode: 0o600 },
  );
  if (results.some((result) => !result.passed)) process.exitCode = 1;
}

export { run, fixture, id, attemptId, response, origin, values };
