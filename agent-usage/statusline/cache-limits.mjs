#!/usr/bin/env node
// Claude Code statusLine script: prints a compact status bar and caches
// rate_limits to ~/.claude/statusline/.usage-cache.json for Herdr's agent-usage mod.
//
// Optional flag for testing: --cache <path>

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const DEFAULT_CACHE = path.join(os.homedir(), ".claude", "statusline", ".usage-cache.json");
const SAME_WINDOW_MS = 3 * 3600_000;
const SAME_5H_WINDOW_MS = 15 * 60_000;
const FIVE_HOUR_MS = 5 * 3600_000;
const KEEP_SAMPLES_MS = 90 * 60_000;
const KEEP_SEEN_MS = 7 * 86_400_000;
const RESET_DROP = 5;
const LOCK_WAIT_MS = 200;
const LOCK_STALE_MS = 2000;

function parseArgs(argv) {
  let cache = DEFAULT_CACHE;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--cache" && argv[i + 1]) cache = path.resolve(argv[++i]);
  }
  return { cache };
}

function toMs(v) {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v === "number" && Number.isFinite(v)) return v < 1e12 ? Math.round(v * 1000) : Math.round(v);
  if (typeof v === "string") {
    const n = Number(v);
    if (Number.isFinite(n)) return n < 1e12 ? Math.round(n * 1000) : Math.round(n);
    const t = Date.parse(v);
    return Number.isFinite(t) ? t : null;
  }
  return null;
}

function clampPct(v) {
  if (typeof v !== "number" || !Number.isFinite(v)) return null;
  return Math.max(0, Math.min(100, Math.round(v * 10) / 10));
}

function readJson(file) {
  try { return JSON.parse(fs.readFileSync(file, "utf8")); } catch { return null; }
}

function canClaimLock(lock) {
  // Read the owner names before checking the age. Even if two writers find
  // the same stale lock, neither can remove the next owner's unique file.
  let owners;
  try { owners = fs.readdirSync(lock); } catch (e) {
    if (e.code === "ENOENT") return true;
    throw e;
  }
  const st = fs.lstatSync(lock, { throwIfNoEntry: false });
  if (!st) return true;
  if (!st.isDirectory() || Date.now() - st.mtimeMs <= LOCK_STALE_MS) return false;
  for (const name of owners) fs.rmSync(path.join(lock, name), { force: true });
  return true;
}

function writeCacheLocked(file, merge) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const lock = file + ".lock";
  const deadline = performance.now() + LOCK_WAIT_MS;
  const sleeper = new Int32Array(new SharedArrayBuffer(4));
  let staging, name, acquired = false;
  try {
    while (performance.now() < deadline) {
      if (canClaimLock(lock)) {
        if (!staging) {
          staging = fs.mkdtempSync(`${lock}-${process.pid}-`);
          name = path.basename(staging);
          fs.writeFileSync(path.join(staging, name), "");
        }
        // A directory rename can replace an empty directory, never another
        // live writer's nonempty one. The owner file doubles as the draft.
        try { fs.renameSync(staging, lock); acquired = true; break; } catch (e) {
          if (e.code !== "EEXIST" && e.code !== "ENOTEMPTY") throw e;
        }
      }
      Atomics.wait(sleeper, 0, 0, Math.min(10, Math.max(0, deadline - performance.now())));
    }
    if (!acquired) return;
    const next = merge(readJson(file) ?? {});
    if (!next) return;
    const draft = path.join(lock, name);
    // Don't recreate a draft that was reclaimed while this process was paused.
    fs.writeFileSync(draft, JSON.stringify(next), { flag: "r+" });
    fs.renameSync(draft, file);
  } finally {
    if (acquired) {
      fs.rmSync(path.join(lock, name), { force: true });
      try { fs.rmdirSync(lock); } catch (e) {
        if (e.code !== "ENOENT" && e.code !== "ENOTEMPTY" && e.code !== "EEXIST") throw e;
      }
    } else if (staging) fs.rmSync(staging, { recursive: true, force: true });
  }
}

// A redraw repeats a session's last percentage. Only a session's own reading
// falling, in a window it was already seen in, establishes an early reset: one
// account's usage only rises inside a window. After such a reset, a session
// still repeating what it said before it is old news and does not raise the
// peak. `seen`: { session id: [its last reading, when it moved there] }.
function mergeWindow(prev, pct, resets, { now, sessionId, jitter, sampleStart }) {
  if (pct === null) return null;
  const prevMs = toMs(prev.resets);
  // A percentage alone is still useful until we have a dated window.
  if (resets === null) return prevMs === null ? { resets: null, peak: pct } : null;
  if (resets <= now || (prevMs !== null && resets < prevMs - jitter)) return null;

  const seen = Object.create(null);
  const samples = [];
  let peak = pct, resetAt = null;
  if (prevMs !== null && Math.abs(prevMs - resets) <= jitter) {
    for (const [id, entry] of Object.entries(prev.seen ?? {})) {
      if (Array.isArray(entry) && Number.isFinite(entry[0]) && Number.isFinite(entry[1]) && now - entry[1] <= KEEP_SEEN_MS) {
        seen[id] = entry;
      }
    }
    for (const s of Array.isArray(prev.samples) ? prev.samples : []) {
      if (!Array.isArray(s) || !Number.isFinite(s[0]) || !Number.isFinite(s[1]) || s[0] < sampleStart || s[0] > now) continue;
      // Old 5h caches stored the last writer, even when an earlier sample was higher.
      if (!samples.length || s[1] >= samples.at(-1)[1]) samples.push(s);
    }
    const prevPeak = Math.max(Number.isFinite(prev.peak) ? prev.peak : pct, samples.at(-1)?.[1] ?? pct);
    const prevSess = sessionId && seen[sessionId];
    const prevReset = Number.isFinite(prev.resetAt) ? prev.resetAt : null;
    // What the session said before the last reset: repeated, it is old news; fallen from, the
    // fall is that reset's, not another one.
    const before = Boolean(prevSess && prevReset !== null && prevSess[1] < prevReset);
    const stale = before && prevSess[0] === pct;
    if (prevSess && !before && pct < prevSess[0] && Math.round((prevPeak - pct) * 10) >= RESET_DROP * 10) {
      samples.length = 0;
      resetAt = now;
    } else {
      peak = stale ? prevPeak : Math.max(prevPeak, pct);
      resetAt = prevReset;
    }
  }
  if (sessionId) seen[sessionId] = seen[sessionId]?.[0] === pct ? seen[sessionId] : [pct, now];
  const last = samples.at(-1);
  if (last && Math.floor(last[0] / 60_000) === Math.floor(now / 60_000)) samples.pop();
  samples.push([now, peak]);
  return { resets: new Date(resets).toISOString(), peak, samples, seen, resetAt };
}

export function updateCache(cacheFile, data, now) {
  const rl = data?.rate_limits;
  if (!rl || typeof rl !== "object") return;

  const fivePct = clampPct(rl.five_hour?.used_percentage);
  const fiveMs = toMs(rl.five_hour?.resets_at);
  const weekPct = clampPct(rl.seven_day?.used_percentage);
  const weekMs = toMs(rl.seven_day?.resets_at);
  if (fivePct === null && weekPct === null) return;

  const sessionId = typeof data?.session_id === "string" && data.session_id ? data.session_id : null;
  writeCacheLocked(cacheFile, (prev) => {
    now ??= Date.now();
    const five = mergeWindow({
      ...(prev.five ?? { resets: prev.fiveHourResets, peak: prev.fiveHour }), samples: prev.fiveHourSamples,
    }, fivePct, fiveMs, { now, sessionId, jitter: SAME_5H_WINDOW_MS, sampleStart: fiveMs - FIVE_HOUR_MS });
    const week = mergeWindow(prev.week ?? { resets: prev.sevenDayResets }, weekPct, weekMs, {
      now, sessionId, jitter: SAME_WINDOW_MS, sampleStart: now - KEEP_SAMPLES_MS,
    });
    if (!five && !week) return;
    const next = { fiveHour: null, fiveHourResets: null, sevenDay: null, sevenDayResets: null, ...prev };
    if (five) {
      const { resets, peak, samples, seen, resetAt } = five;
      next.fiveHour = peak;
      next.fiveHourResets = resets;
      if (samples) {
        next.fiveHourSamples = samples;
        next.five = { resets, peak, seen, ...(resetAt !== null ? { resetAt } : {}) };
      }
    }
    if (week) {
      const { resets, peak, samples, seen, resetAt } = week;
      next.sevenDay = weekPct; // The session's raw reading; week.peak is the believed one.
      next.sevenDayResets = resets;
      if (samples) next.week = { resets, peak, samples, seen, ...(resetAt !== null ? { resetAt } : {}) };
    }
    return next;
  });
}

export function formatLine(data) {
  const parts = [];
  const model = data?.model?.display_name || data?.model?.id;
  if (typeof model === "string" && model.trim()) parts.push(model.trim());
  const ctx = clampPct(data?.context_window?.used_percentage);
  if (ctx !== null) parts.push(`ctx ${Math.round(ctx)}%`);
  const five = clampPct(data?.rate_limits?.five_hour?.used_percentage);
  if (five !== null) parts.push(`5h ${Math.round(five)}%`);
  const week = clampPct(data?.rate_limits?.seven_day?.used_percentage);
  if (week !== null) parts.push(`7d ${Math.round(week)}%`);
  return parts.join(" · ");
}

async function main() {
  const { cache } = parseArgs(process.argv.slice(2));
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  const raw = Buffer.concat(chunks).toString("utf8").trim();
  if (!raw) return;
  const data = JSON.parse(raw);
  const line = formatLine(data);
  if (line) process.stdout.write(line);
  updateCache(cache, data);
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  main().catch(() => {});
}
