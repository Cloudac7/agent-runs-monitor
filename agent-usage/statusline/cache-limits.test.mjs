import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import { updateCache } from "./cache-limits.mjs";

const MIN = 60_000, H = 60 * MIN;
const NOW = Date.parse("2026-12-07T04:00:00Z");
const END = NOW + 2 * H;
const iso = (t) => new Date(t).toISOString();
const reading = (pct, resets = END) => ({ used_percentage: pct, resets_at: resets });
const report = (id, five, week) => ({ session_id: id, rate_limits: { five_hour: five, seven_day: week } });
const read = (file) => JSON.parse(fs.readFileSync(file, "utf8"));

function cacheFile(t) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "statusline-test-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return path.join(dir, "cache.json");
}

const exec = promisify(execFile);
const script = fileURLToPath(new URL("./cache-limits.mjs", import.meta.url));
function statusLine(file, data) {
  const child = exec(process.execPath, [script, "--cache", file], { timeout: 3000 });
  child.child.stdin.end(JSON.stringify(data));
  return child;
}

test("5h redraws keep the peak; older or expired windows cannot replace it", (t) => {
  const file = cacheFile(t);
  const redraws = [["active", 21], ["idle", 16], ["active", 21], ["idle", 16]];
  for (const [i, [id, pct]] of redraws.entries()) {
    updateCache(file, report(id, reading(pct)), NOW + i * MIN);
    assert.equal(read(file).fiveHour, 21);
  }
  const before = read(file);
  assert.deepEqual(before.fiveHourSamples, redraws.map((_, i) => [NOW + i * MIN, 21]));
  assert.equal(before.fiveHourResets, iso(END));
  for (const [at, resets] of [[NOW + 4 * MIN, NOW - 5 * H], [NOW + 5 * MIN, END - 15 * MIN - 1], [END, END]]) {
    updateCache(file, report("idle", reading(80, resets)), at);
    assert.deepEqual(read(file), before);
  }
});

test("5h accepts reset jitter and starts fresh in the next window", (t) => {
  const file = cacheFile(t);
  updateCache(file, report("active", reading(21)), NOW);
  updateCache(file, report("idle", reading(3, END - 15 * MIN)), NOW + MIN);
  assert.equal(read(file).fiveHour, 21);
  updateCache(file, report("idle", reading(3, END + 5 * H)), END);
  const c = read(file);
  assert.equal(c.fiveHour, 3);
  assert.equal(c.fiveHourResets, iso(END + 5 * H));
  assert.deepEqual(c.fiveHourSamples, [[END, 3]]);
  assert.deepEqual(c.five.seen, { idle: [3, END] });
});

test("5h restarts on a changed session reading five points below the peak", (t) => {
  const file = cacheFile(t);
  for (const [i, [id, pct]] of [["active", 21], ["idle", 16], ["idle", 16], ["active", 17]].entries()) {
    updateCache(file, report(id, reading(pct)), NOW + i * MIN);
    assert.equal(read(file).fiveHour, 21);
  }
  updateCache(file, report("active", reading(16)), NOW + 4 * MIN);
  assert.equal(read(file).fiveHour, 16);
  updateCache(file, report("active", reading(18)), NOW + 5 * MIN);
  assert.deepEqual(read(file).fiveHourSamples, [[NOW + 4 * MIN, 16], [NOW + 5 * MIN, 18]]);
  updateCache(file, report("active", reading(9.2)), NOW + 6 * MIN);
  updateCache(file, report("active", reading(4.2)), NOW + 7 * MIN);
  assert.deepEqual(read(file).fiveHourSamples, [[NOW + 7 * MIN, 4.2]]);
});

test("a session rising below another's peak is not a reset", (t) => {
  const file = cacheFile(t);
  updateCache(file, report("a", reading(60)), NOW);
  updateCache(file, report("b", reading(20)), NOW + MIN);
  updateCache(file, report("b", reading(21)), NOW + 2 * MIN);
  const c = read(file);
  assert.equal(c.fiveHour, 60);
  assert.equal(c.five.resetAt, undefined);
});

test("after an early reset, a session repeating its old reading doesn't raise the peak", (t) => {
  const file = cacheFile(t);
  const end = NOW + 48 * H;
  updateCache(file, report("a", reading(90), reading(70, end)), NOW);
  updateCache(file, report("c", reading(75), reading(60, end)), NOW + MIN);
  // a's own readings fall: both windows were reset early.
  updateCache(file, report("a", reading(5), reading(2, end)), NOW + 2 * MIN);
  let c = read(file);
  assert.deepEqual([c.fiveHour, c.week.peak, c.five.resetAt, c.week.resetAt], [5, 2, NOW + 2 * MIN, NOW + 2 * MIN]);
  // c redraws what it said before the reset: old news, twice.
  for (const at of [NOW + 3 * MIN, NOW + 4 * MIN]) {
    updateCache(file, report("c", reading(75), reading(60, end)), at);
    c = read(file);
    assert.deepEqual([c.fiveHour, c.week.peak], [5, 2]);
  }
  // c's first reading after the reset falls from what it said before: not a second reset.
  updateCache(file, report("a", reading(12), reading(5, end)), NOW + 4 * MIN + 30_000);
  updateCache(file, report("c", reading(6), reading(3, end)), NOW + 4 * MIN + 40_000);
  c = read(file);
  assert.deepEqual([c.fiveHour, c.week.peak, c.five.resetAt], [12, 5, NOW + 2 * MIN]);
  // A new session, or c with a new reading, counts.
  updateCache(file, report("d", reading(7), reading(3, end)), NOW + 5 * MIN);
  updateCache(file, report("c", reading(8), reading(4, end)), NOW + 6 * MIN);
  c = read(file);
  assert.deepEqual([c.fiveHour, c.week.peak], [12, 5]);
  updateCache(file, report("c", reading(13), reading(6, end)), NOW + 7 * MIN);
  c = read(file);
  assert.deepEqual([c.fiveHour, c.week.peak], [13, 6]);
  assert.deepEqual(c.fiveHourSamples.map(([, v]) => v), [5, 5, 12, 12, 12, 13]); // the peak, once a minute
});

test("stale weeks leave the raw reading, reset time and weekly history intact", (t) => {
  const file = cacheFile(t);
  const end = NOW + 48 * H;
  updateCache(file, report("active", reading(21), reading(64, end)), NOW);
  updateCache(file, report("idle", null, reading(40, end)), NOW + MIN);
  const before = read(file);
  assert.equal(before.sevenDay, 40);
  assert.equal(before.week.peak, 64);
  for (const [at, resets] of [[NOW + 2 * MIN, NOW - H], [NOW + 3 * MIN, end - 3 * H - 1], [end, end]]) {
    updateCache(file, report("idle", reading(24), reading(90, resets)), at);
    const c = read(file);
    assert.equal(c.fiveHour, 24); // A stale week doesn't block a valid 5h update.
    assert.equal(c.sevenDay, before.sevenDay);
    assert.equal(c.sevenDayResets, before.sevenDayResets);
    assert.deepEqual(c.week, before.week);
  }
});

test("legacy 5h caches recover their in-window sample peak", (t) => {
  const file = cacheFile(t);
  fs.writeFileSync(file, JSON.stringify({
    fiveHour: 16, fiveHourResets: iso(END),
    fiveHourSamples: [[END - 5 * H - 1, 80], [NOW - 2 * MIN, 21], [NOW - MIN, 16]],
  }));
  updateCache(file, report("idle", reading(16)), NOW);
  const c = read(file);
  assert.equal(c.fiveHour, 21);
  assert.deepEqual(c.fiveHourSamples, [[NOW - 2 * MIN, 21], [NOW, 21]]);
  assert.deepEqual(c.five.seen, { idle: [16, NOW] });
  updateCache(file, report("idle", reading(12)), NOW + MIN);
  assert.deepEqual(read(file).fiveHourSamples, [[NOW + MIN, 12]]);
});

test("concurrent writers keep every session and the maximum", async (t) => {
  const file = cacheFile(t);
  fs.mkdirSync(file + ".lock");
  fs.writeFileSync(path.join(file + ".lock", "interrupted-writer"), "");
  const stale = new Date(Date.now() - 3000);
  fs.utimesSync(file + ".lock", stale, stale);
  const end = Date.now() + 2 * H;
  const pcts = [9, 42, 21, 3, 16, 19];
  await Promise.all(pcts.map(async (pct, id) => {
    const { stdout, stderr } = await statusLine(file, report(String(id), reading(pct, end), reading(pct, end + 24 * H)));
    assert.equal(stdout, `5h ${pct}% · 7d ${pct}%`);
    assert.equal(stderr, "");
  }));
  const c = read(file);
  assert.equal(c.fiveHour, Math.max(...pcts));
  assert.equal(c.week.peak, Math.max(...pcts));
  for (const [id, pct] of pcts.entries()) {
    assert.equal(c.five.seen[id][0], pct);
    assert.equal(c.week.seen[id][0], pct);
  }
});

test("a stale lock is reclaimed", (t) => {
  const file = cacheFile(t);
  fs.mkdirSync(file + ".lock");
  const stale = new Date(Date.now() - 3000);
  fs.utimesSync(file + ".lock", stale, stale);
  updateCache(file, report("active", reading(21)), NOW);
  assert.equal(read(file).fiveHour, 21);
  assert.equal(fs.existsSync(file + ".lock"), false);
});

test("a busy lock skips the write within its wait budget", async (t) => {
  const file = cacheFile(t);
  fs.mkdirSync(file + ".lock");
  const start = performance.now();
  updateCache(file, report("active", reading(21)), NOW);
  const elapsed = performance.now() - start;
  assert.ok(elapsed >= 150 && elapsed < 350, `waited ${elapsed} ms`);
  const { stdout, stderr } = await statusLine(file, report("idle", reading(16, Date.now() + H)));
  assert.equal(stdout, "5h 16%");
  assert.equal(stderr, "");
  assert.equal(fs.existsSync(file), false);
  assert.equal(fs.existsSync(file + ".lock"), true);
});

test("cache I/O errors do not suppress the status line", async (t) => {
  const file = cacheFile(t);
  fs.writeFileSync(file, "");
  const { stdout, stderr } = await statusLine(path.join(file, "not-a-directory"), {
    ...report("active", reading(21, Date.now() + H)), model: { display_name: "Claude" },
  });
  assert.equal(stdout, "Claude · 5h 21%");
  assert.equal(stderr, "");
});
