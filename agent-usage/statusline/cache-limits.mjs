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

function writeAtomic(file, obj) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = path.join(path.dirname(file), `.${path.basename(file)}.${process.pid}.${Math.random().toString(36).slice(2)}.tmp`);
  try {
    fs.writeFileSync(tmp, JSON.stringify(obj));
    fs.renameSync(tmp, file);
  } catch {
    try { fs.rmSync(tmp, { force: true }); } catch {}
  }
}

export function updateCache(cacheFile, data, now = Date.now()) {
  const rl = data?.rate_limits;
  if (!rl || typeof rl !== "object") return;

  const fivePct = clampPct(rl.five_hour?.used_percentage);
  const fiveMs = toMs(rl.five_hour?.resets_at);
  const weekPct = clampPct(rl.seven_day?.used_percentage);
  const weekMs = toMs(rl.seven_day?.resets_at);
  if (fivePct === null && weekPct === null) return;

  const prev = readJson(cacheFile);
  const sessionId = typeof data?.session_id === "string" && data.session_id ? data.session_id : null;

  const next = {
    fiveHour: fivePct !== null ? fivePct : (typeof prev?.fiveHour === "number" ? prev.fiveHour : null),
    fiveHourResets: fivePct !== null ? (fiveMs !== null ? new Date(fiveMs).toISOString() : null) : (prev?.fiveHourResets ?? null),
    sevenDay: weekPct !== null ? weekPct : (typeof prev?.sevenDay === "number" ? prev.sevenDay : null),
    sevenDayResets: weekPct !== null ? (weekMs !== null ? new Date(weekMs).toISOString() : null) : (prev?.sevenDayResets ?? null),
  };

  if (weekPct !== null && weekMs !== null) {
    const resetsIso = new Date(weekMs).toISOString();
    const pw = prev?.week && typeof prev.week === "object" ? prev.week : null;
    const prevMs = toMs(pw?.resets);
    const sameWindow = prevMs !== null && Math.abs(prevMs - weekMs) <= SAME_WINDOW_MS;

    let seen = {};
    let samples = [];
    let peak = weekPct;

    if (sameWindow) {
      if (pw.seen && typeof pw.seen === "object") {
        for (const [id, entry] of Object.entries(pw.seen)) {
          if (Array.isArray(entry) && Number.isFinite(entry[0]) && Number.isFinite(entry[1]) && now - entry[1] <= KEEP_SEEN_MS) {
            seen[id] = [entry[0], entry[1]];
          }
        }
      }
      const prevPeak = typeof pw.peak === "number" && Number.isFinite(pw.peak) ? pw.peak : weekPct;
      const prevSess = sessionId ? seen[sessionId] : null;
      const resetDetected = Boolean(prevSess && prevSess[0] !== weekPct && weekPct <= prevPeak - RESET_DROP);

      if (resetDetected) {
        peak = weekPct;
        samples = [[now, peak]];
      } else {
        peak = Math.max(prevPeak, weekPct);
        samples = (Array.isArray(pw.samples) ? pw.samples : [])
          .filter((s) => Array.isArray(s) && Number.isFinite(s[0]) && Number.isFinite(s[1]) && now - s[0] <= KEEP_SAMPLES_MS && s[0] <= now)
          .map((s) => [s[0], s[1]]);
        const last = samples[samples.length - 1];
        if (last && Math.floor(last[0] / 60_000) === Math.floor(now / 60_000)) samples.pop();
        samples.push([now, peak]);
      }
    } else {
      samples = [[now, peak]];
    }

    if (sessionId) seen[sessionId] = [weekPct, now];
    next.week = { resets: resetsIso, peak, samples, seen };
  } else if (prev?.week) {
    next.week = prev.week;
  }

  if (fivePct !== null && fiveMs !== null) {
    const prevFiveMs = toMs(prev?.fiveHourResets);
    const same5h = prevFiveMs !== null && Math.abs(prevFiveMs - fiveMs) <= SAME_5H_WINDOW_MS;
    const winStart = fiveMs - FIVE_HOUR_MS;
    const prevSamples = same5h && Array.isArray(prev?.fiveHourSamples)
      ? prev.fiveHourSamples
          .filter((s) => Array.isArray(s) && Number.isFinite(s[0]) && Number.isFinite(s[1]) && s[0] >= winStart && s[0] <= now)
          .map((s) => [s[0], s[1]])
      : [];
    const last5 = prevSamples[prevSamples.length - 1];
    if (last5 && Math.floor(last5[0] / 60_000) === Math.floor(now / 60_000)) prevSamples.pop();
    prevSamples.push([now, fivePct]);
    next.fiveHourSamples = prevSamples;
  } else if (Array.isArray(prev?.fiveHourSamples)) {
    next.fiveHourSamples = prev.fiveHourSamples;
  }

  writeAtomic(cacheFile, next);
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
  updateCache(cache, data, Date.now());
  const line = formatLine(data);
  if (line) process.stdout.write(line);
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  main().catch(() => {});
}
