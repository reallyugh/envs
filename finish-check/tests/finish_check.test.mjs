// No model needed:  node --experimental-strip-types --test finish-check/tests/finish_check.test.mjs   (Node 22.6 or newer)
// The last test also runs the real Pi against a scripted stand-in for the model; it is skipped when `pi` (or PI_BIN) is not there.
import assert from "node:assert/strict";
import { execFile, execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import finishCheck, { MESSAGE } from "../finish_check.ts";

function load() {
  const handlers = {};
  finishCheck({ on: (name, fn) => (handlers[name] = fn) });
  return handlers;
}
const event = (over = {}, stopReason = "stop") => ({
  context: { contextMessages: [{ role: "assistant", stopReason }] },
  outcome: "completed", continue: false, entries: [{ type: "earlier" }], ...over,
});

test("asks at the first finish, once, and keeps what other handlers added", () => {
  const h = load();
  const out = h.agent_before_settle(event());
  assert.equal(out.continue, true);
  assert.deepEqual(out.entries.map((e) => e.type), ["earlier", "custom_message"]);
  assert.equal(out.entries[1].content, MESSAGE);
  assert.equal(h.agent_before_settle(event()), undefined);
});

test("stays quiet after an error, a cut-off reply, or when the run goes on anyway", () => {
  for (const e of [event({ outcome: "failed" }), event({}, "length"), event({ continue: true })])
    assert.equal(load().agent_before_settle(e), undefined);
});

test("stays quiet at the turn limit", () => {
  const h = load();
  for (let i = 0; i < 30; i++) h.turn_end();
  assert.equal(h.agent_before_settle(event()), undefined);
});

test("stays quiet when less than a minute of the time limit is left", (t) => {
  let now = 0;
  t.mock.method(Date, "now", () => now);
  const h = load();
  now = 661_000;
  assert.equal(h.agent_before_settle(event()), undefined);
});

const PI = process.env.PI_BIN || "pi";
let hasPi = true;
try { execFileSync(PI, ["--version"], { stdio: "ignore" }); } catch { hasPi = false; }

test("real Pi: the model gets one more turn with the message", { skip: !hasPi, timeout: 90_000 }, async (t) => {
  const bodies = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (d) => (body += d));
    req.on("end", () => {
      bodies.push(body);
      res.writeHead(200, { "content-type": "text/event-stream" });
      const chunk = (delta, finish_reason = null) =>
        res.write(`data: ${JSON.stringify({ id: "x", object: "chat.completion.chunk", created: 0, model: "fake", choices: [{ index: 0, delta, finish_reason }] })}\n\n`);
      chunk({ role: "assistant", content: "Done." });
      chunk({}, "stop");
      res.end("data: [DONE]\n\n");
    });
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  t.after(() => server.close());
  const dir = mkdtempSync(join(tmpdir(), "finish-check-"));
  writeFileSync(join(dir, "models.json"), JSON.stringify({ providers: { fake: {
    baseUrl: `http://127.0.0.1:${server.address().port}/v1`, api: "openai-completions", apiKey: "none", models: [{ id: "fake" }] } } }));
  const run = (extra) => new Promise((ok, no) => {
    const child = execFile(PI, ["--offline", "-ne", "-ns", "-nc", ...extra, "--provider", "fake", "--model", "fake", "--print", "hello"],
      { cwd: dir, env: { ...process.env, PI_CODING_AGENT_DIR: dir }, timeout: 60_000 }, (e) => (e ? no(e) : ok()));
    child.stdin.end();
  });
  await run([]);
  assert.equal(bodies.length, 1);
  bodies.length = 0;
  await run(["-e", fileURLToPath(new URL("../finish_check.ts", import.meta.url))]);
  assert.equal(bodies.length, 2);
  assert.ok(!bodies[0].includes("Before you finish"));
  assert.ok(bodies[1].includes("Before you finish, check your work once."));
});
