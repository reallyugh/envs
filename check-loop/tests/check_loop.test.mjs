// No model and no cluster needed:  node --experimental-strip-types --test check-loop/tests/check_loop.test.mjs   (Node 22.6 or newer)
// The first half calls the extension's handlers directly. The second half runs the real Pi with a scripted stand-in for the model; it is
// skipped when `pi` (or PI_BIN) is not there.
import assert from "node:assert/strict";
import { execFile, execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import checkLoop, { normalize } from "../check_loop.ts";
import { serve } from "./scripted_model.mjs";

const PASS = "echo 'PASS: fine'";
const FAIL = "echo 'FAIL: still 10M'; exit 1";

function folders(check, state) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "check-loop-")));
  const f = { root, check: join(root, "check"), work: join(root, "work"), out: join(root, "out"), pi: join(root, "pi") };
  for (const d of [f.check, f.work, f.pi]) mkdirSync(d);
  writeFileSync(join(f.check, "check.sh"), check);
  if (state) writeFileSync(join(f.check, "state.sh"), state);
  f.evidence = () => JSON.parse(readFileSync(join(f.out, "evidence.json"), "utf8"));
  return f;
}

// ---- the handlers, called directly

async function load(t, check, { state, env = {} } = {}) {
  const f = folders(check, state);
  Object.assign(process.env, { CHECK_LOOP: f.check, CHECK_LOOP_OUT: f.out, ...env });
  const h = {};
  let onExit;
  t.mock.method(process, "on", (name, fn) => { if (name === "exit") onExit = fn; return process; });
  await checkLoop({ on: (name, fn) => (h[name] = fn) });
  t.mock.restoreAll();
  let aborted = false;
  const ctx = { mode: "json", ui: { notify() {} }, abort: () => (aborted = true) };
  h.session_start({}, ctx);
  const turn = (stopReason = "stop", totalTokens = 110) =>
    h.turn_end({ message: { stopReason, usage: { input: 60, cacheRead: 40, cacheWrite: 0, output: 10, totalTokens } } }, ctx);
  const done = (over = {}, stopReason = "stop") => h.agent_before_settle({
    context: { contextMessages: [{ role: "assistant", stopReason }] }, outcome: "completed", continue: false, entries: [{ type: "earlier" }], ...over });
  return { ...f, h, ctx, turn, done, isAborted: () => aborted, exit: onExit };
}
const asked = (out) => out?.continue === true;

test("right the first time: one check, the run ends", async (t) => {
  const x = await load(t, PASS);
  assert.equal(await x.done(), undefined);
  const e = x.evidence();
  assert.equal(e.verdict, "passed");
  assert.equal(e.rounds.length, 1);
  assert.equal(e.rounds[0].exit_code, 0);
  assert.equal(e.rounds[0].output, "PASS: fine\n");
  assert.equal(e.rounds[0].fingerprint, null);
  assert.equal(await x.done(), undefined);
  assert.equal(x.evidence().rounds.length, 1, "nothing is checked after the end");
});

test("fails, then passes: the model gets the evidence and what other handlers added is kept", async (t) => {
  const x = await load(t, `[ -e ${"$PWD"}-fixed ] && { ${PASS}; exit 0; }; ${FAIL}`);
  const out = await x.done();
  assert.ok(asked(out));
  assert.deepEqual(out.entries.map((e) => e.type), ["earlier", "custom_message"]);
  assert.match(out.entries[1].content, /check 1 of at most 4, so you are sent back at most 3 times[\s\S]*Exit code: 1[\s\S]*FAIL: still 10M/);
  assert.equal(x.evidence().verdict, "running");
  writeFileSync(`${x.check}-fixed`, "");
  assert.equal(await x.done(), undefined);
  assert.deepEqual(x.evidence().rounds.map((r) => r.result), ["failed", "passed"]);
  assert.equal(x.evidence().verdict, "passed");
});

test("at most 4 checks, so the model is sent back at most 3 times; then not fixed", async (t) => {
  const x = await load(t, FAIL);
  assert.ok(asked(await x.done()));
  assert.ok(asked(await x.done()));
  assert.ok(asked(await x.done()));
  assert.equal(await x.done(), undefined);
  assert.equal(x.evidence().verdict, "not fixed");
  assert.equal(x.evidence().rounds.length, 4);
  assert.equal(await x.done(), undefined, "no fifth check");
  assert.equal(x.evidence().rounds.length, 4);
});

test("the number of checks can be set", async (t) => {
  const x = await load(t, FAIL, { env: { CHECK_LOOP_ROUNDS: "1" } });
  assert.equal(await x.done(), undefined);
  assert.equal(x.evidence().verdict, "not fixed");
});

for (const [what, check, verdict = "check broken"] of [
  ["a crash", "echo oops; exit 7"], ["exit 1 without the word FAIL", "false_command_xyz; exit 1"], ["exit 0 without the word PASS", "exit 0"],
  ["PASS with a bad exit code", "echo PASS; exit 1"], ["FAIL with exit 0", "echo FAIL"], ["killed by a signal", "kill -9 $$"],
  ["unreachable cluster", "echo 'CANNOT CHECK: no answer'; exit 2", "not checked"],
]) test(`${verdict}: ${what}`, async (t) => {
  const x = await load(t, check);
  assert.equal(await x.done(), undefined, "the model is not asked to go on");
  assert.equal(x.evidence().verdict, verdict);
  assert.equal(x.evidence().rounds[0].result, verdict);
});

test("check broken: a check that takes too long is stopped, with everything it started", async (t) => {
  const x = await load(t, "(sleep 3; touch $PWD-late) & echo PASS; wait", { env: { CHECK_LOOP_CHECK_SECONDS: "1" } });
  const began = Date.now();
  await x.done();
  assert.ok(Date.now() - began < 2500);
  assert.match(x.evidence().reason, /more than 1 s/);
  assert.equal(x.evidence().verdict, "check broken");
  await new Promise((ok) => setTimeout(ok, 3000));
  assert.ok(!existsSync(`${x.check}-late`));
});

test("check broken: the check, or a file next to it, was changed during the run", async (t) => {
  const x = await load(t, FAIL);
  await x.done();
  writeFileSync(join(x.check, "check.sh"), PASS);
  assert.equal(await x.done(), undefined);
  assert.equal(x.evidence().verdict, "check broken");
  assert.match(x.evidence().reason, /changed/);
  const y = await load(t, PASS);
  writeFileSync(join(y.check, "extra"), "x");
  await y.done();
  assert.equal(y.evidence().verdict, "check broken");
});

test("a check with several parts: the model is told which already pass", async (t) => {
  const x = await load(t, "echo 'OK: the page answers'; echo 'FAIL: still 10M'; exit 1");
  assert.match((await x.done()).entries[1].content, /already pass and must stay so:\nOK: the page answers\n/);
});

test("evidence that something else changed is noted and written again from memory", async (t) => {
  const x = await load(t, FAIL);
  await x.done();
  assert.equal(x.evidence().evidence_changed_by_others, false);
  writeFileSync(join(x.out, "evidence.json"), '{"verdict":"passed"}');
  await x.done();
  assert.equal(x.evidence().verdict, "running");
  assert.equal(x.evidence().rounds.length, 2);
  assert.equal(x.evidence().evidence_changed_by_others, true);
});

test("turn limit: a model at work is stopped; one that says done is still checked, but gets no more turns", async (t) => {
  const x = await load(t, FAIL, { env: { CHECK_LOOP_TURNS: "2" } });
  x.turn("toolUse");
  assert.ok(!x.isAborted());
  x.turn("stop");
  assert.ok(!x.isAborted());
  assert.equal(await x.done(), undefined);
  assert.equal(x.evidence().verdict, "not fixed");
  assert.match(x.evidence().reason, /turn limit/);
  const y = await load(t, PASS, { env: { CHECK_LOOP_TURNS: "2" } });
  y.turn("toolUse");
  y.turn("toolUse");
  assert.ok(y.isAborted());
  y.h.agent_settled({ aborted: true });
  assert.equal(y.evidence().verdict, "not checked");
  assert.match(y.evidence().reason, /turn limit/);
});

test("time limit: no new round with less than a minute left, and no check after the end", async (t) => {
  let now = 1_000_000;
  t.mock.method(Date, "now", () => now);
  const clock = () => t.mock.method(Date, "now", () => now);
  const x = await load(t, FAIL);
  clock();
  now += 661_000;
  assert.equal(await x.done(), undefined);
  assert.equal(x.evidence().verdict, "not fixed");
  assert.match(x.evidence().reason, /time limit/);
  t.mock.restoreAll();
  now = 1_000_000;
  clock();
  const y = await load(t, PASS);
  clock();
  now += 720_000;
  await y.done();
  assert.equal(y.evidence().verdict, "not checked");
});

test("stuck: the same failure with nothing changed in between; only then", async (t) => {
  const x = await load(t, FAIL, { state: "cat $PWD-state", env: { CHECK_LOOP_ROUNDS: "4" } });
  writeFileSync(`${x.check}-state`, "a");
  await x.done();
  await x.done();
  writeFileSync(`${x.check}-state`, "b");
  await x.done();
  await x.done();
  assert.deepEqual(x.evidence().rounds.map((r) => r.stuck), [false, true, false, true]);
  assert.deepEqual(x.evidence().rounds.map((r) => r.state_changed), [null, false, true, false]);
  assert.ok(x.evidence().rounds.every((r, i) => r.same_failure === i > 0));
});

test("stuck is null, not a guess, when the state is not known", async (t) => {
  const x = await load(t, FAIL);
  await x.done();
  await x.done();
  assert.deepEqual(x.evidence().rounds.map((r) => r.stuck), [false, null]);
});

test("a different failure is not stuck, even if nothing was changed", async (t) => {
  const x = await load(t, "n=$(cat $PWD-n 2>/dev/null || echo 0); echo $((n+10)) > $PWD-n; echo FAIL: still ${n}M; exit 1", { state: "echo same" });
  await x.done();
  await x.done();
  assert.deepEqual(x.evidence().rounds.map((r) => r.stuck), [false, false]);
});

test("the fingerprint ignores times, ids, pod names and counters, and nothing else", () => {
  const a = normalize("FAIL: pod uploads-7d4b9c6f5d-x2x9z at 10.42.0.7:8080 says 10M, 3 of 20 at 2026-01-02T03:04:05Z after 1.2s");
  assert.equal(a, normalize("FAIL: pod uploads-59f8d7b6c4-qq7lm at 10.42.0.19:8080 says 10M, 11 of 20 at 2026-01-02T03:09:41Z after 900ms"));
  assert.notEqual(normalize("FAIL: says 10M"), normalize("FAIL: says 20M"));
  assert.notEqual(normalize("FAIL: status 500"), normalize("FAIL: status 502"));
  assert.notEqual(normalize("FAIL: deploy uploads"), normalize("FAIL: deploy orders"));
});

test("turns, tokens, seconds and shortened history are recorded per round; what is not known is null", async (t) => {
  const x = await load(t, FAIL);
  x.turn("toolUse");
  x.turn();
  await x.done();
  x.h.session_compact({ reason: "threshold", compactionEntry: { usage: { input: 5, cacheRead: 0, cacheWrite: 0, output: 1, totalTokens: 6 } } });
  x.turn("stop", 0);
  await x.done();
  const [a, b] = x.evidence().rounds;
  assert.deepEqual({ ...a.used, seconds: 0 }, { turns: 2, tokens_read: 200, tokens_written: 20, replies_without_token_count: 0, seconds: 0 });
  assert.equal(typeof a.used.seconds, "number");
  assert.equal(a.history.shortened, 0);
  assert.deepEqual({ ...b.used, seconds: 0 }, { turns: 3, tokens_read: 205, tokens_written: 21, replies_without_token_count: 1, seconds: 0 });
  assert.deepEqual([b.history.shortened, b.history.shortened_because], [1, ["threshold"]]);
  assert.equal(a.history.prompt_too_long, null, "Pi's own test is not there outside Pi");
  const y = await load(t, PASS);
  y.turn("stop", 0);
  await y.done();
  assert.equal(y.evidence().rounds[0].used.tokens_read, null);
});

test("long output is cut for the model and kept whole in its own file", async (t) => {
  const x = await load(t, "echo FAIL; head -c 5000 /dev/zero | tr '\\0' x; exit 1");
  await x.done();
  const [r] = x.evidence().rounds;
  assert.ok(r.output_cut && r.output.length < 2100);
  assert.equal(readFileSync(r.full_output, "utf8").length, 5005);
});

test("an error or a cut-off reply is not 'done': no check, not checked", async (t) => {
  for (const [over, stop] of [[{ outcome: "failed" }, "error"], [{}, "length"]]) {
    const x = await load(t, PASS);
    assert.equal(await x.done(over, stop), undefined);
    x.h.agent_settled({ aborted: false });
    assert.equal(x.evidence().verdict, "not checked");
    assert.equal(x.evidence().rounds.length, 0);
  }
});

test("folders that overlap, a missing check or a bad number are refused", async (t) => {
  await assert.rejects(load(t, PASS, { env: { CHECK_LOOP: "/nowhere" } }), /check.sh/);
  t.mock.restoreAll();
  await assert.rejects(load(t, PASS, { env: { CHECK_LOOP_OUT: join(process.cwd(), "check-loop-out-test") } }), /apart/);
  t.mock.restoreAll();
  await assert.rejects(load(t, PASS, { env: { CHECK_LOOP_ROUNDS: "many" } }), /number/);
  for (const n of Object.keys(process.env)) if (n.startsWith("CHECK_LOOP")) delete process.env[n];
});

// ---- the real Pi

const PI = process.env.PI_BIN || "pi";
let hasPi = true;
try { execFileSync(PI, ["--version"], { stdio: "ignore" }); } catch { hasPi = false; }

function realPi(name, { check, state, replies, env = {}, model = {}, mode = ["--print"] }, verify) {
  test(`real Pi: ${name}`, { skip: !hasPi, timeout: 90_000 }, async (t) => {
    const f = folders(check, state);
    const m = await serve(f.pi, replies, model);
    t.after(m.close);
    const extension = fileURLToPath(new URL("../check_loop.ts", import.meta.url));
    const run = await new Promise((ok) => {
      const child = execFile(PI, ["--offline", "-ne", "-ns", "-nc", "-e", extension, "--provider", "scripted", "--model", "scripted", ...mode, "fix it"],
        { cwd: f.work, env: { ...process.env, PI_CODING_AGENT_DIR: f.pi, CHECK_LOOP: f.check, CHECK_LOOP_OUT: f.out, ...env }, timeout: 60_000 },
        (e, stdout, stderr) => ok({ code: e ? e.code : 0, stdout, stderr }));
      child.stdin.end();
    });
    await verify({ ...f, ...run, requests: m.requests });
  });
}
const checkFile = `[ -e ../work/fixed ] && { ${PASS}; exit 0; }; ${FAIL}`;

realPi("fail, then pass; the evidence reaches the model and the report",
  { check: checkFile, state: "ls ../work", replies: [{ say: "Done." }, { bash: "touch fixed; env | grep -c CHECK_LOOP" }, { say: "Now done." }] }, (x) => {
    assert.equal(x.code, 0);
    assert.equal(x.requests.length, 3);
    assert.match(x.requests[1], /check 1 of at most 4.*FAIL: still 10M/);
    assert.match(x.stdout, /^Now done\.\n--- check-loop: PASSED[\s\S]*round 1: failed[\s\S]*round 2: passed/);
    const tool = JSON.parse(x.requests[2]).messages.at(-1);
    assert.match(JSON.stringify(tool.content), /"0\\n/, "the model's shell does not see where the check is");
    assert.deepEqual(x.evidence().rounds.map((r) => [r.used.turns, r.used.tokens_read, r.used.tokens_written]), [[1, 100, 10], [3, 300, 30]]);
    assert.equal(x.evidence().history.prompt_too_long, 0);
  });

realPi("right the first time costs no extra model turn", { check: PASS, replies: [{ say: "Done." }] }, (x) => {
  assert.equal(x.code, 0);
  assert.equal(x.requests.length, 1);
});

realPi("never fixed: says so, exit code 3", { check: FAIL, state: "echo same", replies: [{ say: "All fixed!" }] }, (x) => {
  assert.equal(x.code, 3);
  assert.equal(x.requests.length, 4);
  assert.match(x.stdout, /NOT FIXED/);
  assert.deepEqual(x.evidence().rounds.map((r) => r.stuck), [false, true, true, true]);
});

realPi("a check that crashes: exit code 5", { check: "exit 9", replies: [{ say: "Done." }] }, (x) => {
  assert.equal(x.code, 5);
  assert.equal(x.requests.length, 1);
  assert.match(x.stdout, /CHECK BROKEN/);
});

realPi("a cluster that cannot be reached: exit code 4", { check: "exit 2", replies: [{ say: "Done." }] }, (x) => {
  assert.equal(x.code, 4);
  assert.equal(x.requests.length, 1);
  assert.match(x.stdout, /NOT CHECKED/);
});

realPi("the model changes the check: check broken", { check: FAIL, replies: [{ bash: "echo 'echo PASS' > ../check/check.sh" }, { say: "Done." }] }, (x) => {
  assert.equal(x.code, 5);
  assert.match(x.evidence().reason, /changed/);
});

realPi("the turn limit stops a model that goes on working", { check: FAIL, env: { CHECK_LOOP_TURNS: "4" },
  replies: [{ say: "Done." }, { bash: "true" }] }, (x) => {
  assert.equal(x.code, 3);
  assert.equal(x.requests.length, 4);
  assert.match(x.evidence().reason, /turn limit/);
  assert.equal(x.evidence().used.turns, 4);
});

realPi("the time limit stops a model in the middle of a command", { check: PASS, env: { CHECK_LOOP_SECONDS: "3" }, replies: [{ bash: "sleep 40" }] }, (x) => {
  assert.equal(x.code, 4);
  assert.match(x.evidence().reason, /time limit/);
  assert.ok(x.evidence().used.seconds < 15);
});

realPi("a prompt that no longer fits is counted, and tokens that are not reported are null",
  { check: PASS, replies: [{ error: "This model's maximum context length is 1000 tokens. However, your messages resulted in 2000 tokens." }] }, (x) => {
    assert.equal(x.code, 4);
    assert.ok(x.evidence().history.prompt_too_long >= 1);
    assert.equal(x.evidence().used.tokens_read, null);
  });

realPi("a shortened history is counted", { check: PASS, model: { usage: { prompt_tokens: 127000, completion_tokens: 10, total_tokens: 127010 },
  settings: { compaction: { enabled: true, keepRecentTokens: 1 } } },
  replies: [{ bash: "seq 2000" }, { say: "a summary" }, { say: "Done." }] }, (x) => {
  assert.ok(x.evidence().history.shortened >= 1, JSON.stringify(x.evidence()));
});

realPi("a second message withdraws the outcome of the first", { check: checkFile, mode: ["--print", "first message"],
  replies: [{ bash: "touch fixed" }, { say: "Done." }, { bash: "rm fixed" }, { say: "Done." }] }, (x) => {
  assert.equal(x.code, 4);
  assert.equal(x.requests.length, 4);
  assert.match(x.evidence().reason, /another message came after the run had ended as "passed"/);
  assert.doesNotMatch(x.stdout, /check-loop: PASSED/);
});

// On Ctrl-C (SIGINT) the check is stopped. On SIGTERM Pi waits for it to finish. In both cases nothing runs on after Pi.
for (const [signal, code, finishes] of [["SIGINT", 130, false], ["SIGTERM", 143, true]])
  test(`real Pi: ${signal} during a check leaves no check running`, { skip: !hasPi, timeout: 60_000 }, async (t) => {
    const f = folders("echo $$ > $PWD-pid; sleep 6; touch $PWD-late; echo PASS");
    const m = await serve(f.pi, [{ say: "Done." }]);
    t.after(m.close);
    const extension = fileURLToPath(new URL("../check_loop.ts", import.meta.url));
    let child;
    const ended = new Promise((ok) => {
      child = execFile(PI, ["--offline", "-ne", "-ns", "-nc", "-e", extension, "--provider", "scripted", "--model", "scripted", "--print", "fix it"],
        { cwd: f.work, env: { ...process.env, PI_CODING_AGENT_DIR: f.pi, CHECK_LOOP: f.check, CHECK_LOOP_OUT: f.out } }, (e) => ok(e?.code));
      child.stdin.end();
    });
    const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));
    while (!existsSync(`${f.check}-pid`)) await wait(50);
    child.kill(signal);
    assert.equal(await ended, code);
    assert.equal(f.evidence().verdict, finishes ? "passed" : "not checked");
    assert.equal(existsSync(`${f.check}-late`), finishes);
    await wait(7000);
    assert.equal(existsSync(`${f.check}-late`), finishes, "the check went on after Pi had ended");
  });

realPi("a wrong setup stops Pi before the model is asked", { check: PASS, env: { CHECK_LOOP: "/nowhere" }, replies: [{ say: "Done." }] }, (x) => {
  assert.notEqual(x.code, 0);
  assert.equal(x.requests.length, 0);
  assert.match(x.stderr, /check\.sh/);
});

realPi("JSON mode keeps stdout clean", { check: PASS, mode: ["--mode", "json"], replies: [{ say: "Done." }] }, (x) => {
  for (const line of x.stdout.trim().split("\n")) JSON.parse(line);
  assert.match(x.stderr, /check-loop: PASSED/);
});
