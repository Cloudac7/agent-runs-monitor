// Changed by Cloudac7 from the agent-usage mod of Herdr Power Tools (Apache-2.0, Copyright 2026 Stefano Ginella): see agent-usage/NOTICE.
// A limit reading as words and as a block: the dialog's verdict and limits column, and the sidebar
// widget say it this way. Nothing in it touches the app, so it runs under
// node (limits.test.mjs).
//
//   fromCache()  the statusline's cache file as a weekly reading (the collector's rule, stateless)
//   codexLast()  the widget's Codex reading of a session file; codexPick() it or the dialog's
//   limitBlock() one limit: its percentage, the even-pace point, the verdict, the reset
//   danger()     how bad a block is; byDanger() sorts blocks, the most in danger first
//   verdict()    the dialog's two lines for one agent's weekly limit
//   short()      the sidebar widget's few words; widgetRows() its rows, by each agent's chosen window
//   resetWords() when a window resets, for the widget's tooltips

import { pace, verdict as gauge, burn, BURN_KEEP_MS, usableMsBetween, formatBudget, formatRate, WEEK_MS, HOUR_MS, USABLE_DAY_MS, localMidnight } from "./pace.js";

const DAY_MS = 86_400_000;
export const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
const pad = (n) => (n < 10 ? "0" : "") + n;
export const clock = (ms) => { const t = new Date(ms); return `${pad(t.getHours())}:${pad(t.getMinutes())}`; };

// "今天", "明天" or the weekday ("周五").
export function dayWord(ms, now) {
  const d = localMidnight(ms), today = localMidnight(now);
  if (d === today) return "今天";
  const next = new Date(today); next.setDate(next.getDate() + 1);
  if (d === next.getTime()) return "明天";
  return WEEKDAYS[new Date(ms).getDay()];
}
// "周五 11:32", or "今天 11:32".
export function shortWhen(ms, now) {
  return `${dayWord(ms, now)} ${clock(ms)}`;
}
// "3 天 19 小时", "5 小时 12 分", "40 分钟".
export function span(ms) {
  const m = Math.max(0, Math.floor(ms / 60_000)), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
  return d > 0 ? `${d} 天 ${h} 小时` : h > 0 ? `${h} 小时 ${m % 60} 分` : `${m % 60} 分钟`;
}
// A span as said aloud: to the hour ("1 天 21 小时", "5 小时"), with minutes under three hours
// ("2 小时 20 分").
export function dur(ms) {
  if (ms < 3 * HOUR_MS) {
    const m = Math.max(0, Math.round(ms / 60_000)), h = Math.floor(m / 60);
    return h > 0 ? (m % 60 ? `${h} 小时 ${m % 60} 分` : `${h} 小时`) : `${m} 分钟`;
  }
  const h = Math.round(ms / HOUR_MS), d = Math.floor(h / 24);
  return d > 0 ? (h % 24 ? `${d} 天 ${h % 24} 小时` : `${d} 天`) : `${h} 小时`;
}
// A window's tag in labels: "周", "5h", or a shorter Codex window's own length ("1h", "30m").
export function windowTag(windowMs) {
  if (windowMs >= DAY_MS) return "周";
  const m = Math.round(windowMs / 60_000);
  return m % 60 === 0 ? `${m / 60}h` : `${m}m`;
}

// A run-out time moves by many minutes between readings: it is said to the half hour.
export const HALF_HOUR = 30 * 60_000;
export function dryAt(ms) { return Math.round(ms / HALF_HOUR) * HALF_HOUR; }

// The statusline's cache: the highest of its 7-day reading, the week's peak and its samples, when
// they are of the same window; the peak alone when the statusline keeps each session's last
// reading (`week.seen`): then the peak is what it believes, and the 7-day reading may be an idle
// session's. collect.mjs's rule without a state folder (claudeStep(null)): the widget's fallback
// when node can't run the collector's limits step.
export function fromCache(text) {
  let c;
  try { c = JSON.parse(text); } catch { return null; }
  if (!c || typeof c !== "object") return null;
  const ms = (x) => { if (x === null || x === undefined) return null; const t = typeof x === "number" ? x : Date.parse(x); return Number.isFinite(t) ? t : null; };
  const fiveHour = fiveFromCache(c, ms);
  // A five-hour reading stands without a weekly one.
  if (typeof c.sevenDay !== "number") return fiveHour ? { pct: null, resets: null, samples: [], fiveHour } : null;
  const resets = ms(c.sevenDayResets);
  let pct = c.sevenDay;
  const w = c.week && typeof c.week === "object" ? c.week : null;
  const samples = w && Array.isArray(w.samples) && ms(w.resets) === resets ? w.samples.filter((s) => Array.isArray(s) && Number.isFinite(s[1])) : [];
  const judged = w && ms(w.resets) === resets && typeof w.peak === "number" && w.seen && typeof w.seen === "object";
  if (judged) pct = w.peak;
  else {
    if (w && ms(w.resets) === resets && typeof w.peak === "number") pct = Math.max(pct, w.peak);
    for (const s of samples) pct = Math.max(pct, s[1]);
  }
  return { pct, resets, samples, fiveHour };
}

// The five-hour reading of the cache: the highest of its reading and its samples of the same
// window. A statusline from before the five-hour guard wrote whatever the last session held,
// an idle session's lower reading too; the samples kept the window's real ones.
function fiveFromCache(c, ms) {
  if (typeof c.fiveHour !== "number") return null;
  const resets = ms(c.fiveHourResets);
  let pct = c.fiveHour;
  if (resets !== null && Array.isArray(c.fiveHourSamples)) {
    for (const s of c.fiveHourSamples) {
      if (Array.isArray(s) && Number.isFinite(s[0]) && Number.isFinite(s[1]) && s[0] >= resets - 5 * HOUR_MS && s[0] <= resets) pct = Math.max(pct, s[1]);
    }
  }
  return { pct, resets };
}

// The widget's Codex, by collect.mjs's rules: readings of a window whose resets are this close
// are of the same window (CODEX_JITTER_MS); a reading this many points under the believed one is
// held (CHECK_POINTS), and believed as a reset once one at least CONFIRM_MS later is as low; lines
// of a session file this close in time are a copy of another thread's history (CODEX_BURST_MS).
const JITTER = 3 * HOUR_MS;
const RESET_POINTS = 3;
const CONFIRM_MS = 10 * 60_000;
const BURST_MS = 50;

// A rate_limits line of a Codex session file: { at, week, short } (each { pct, resets, windowMs }),
// with `own` when it is a model's own limit (Spark's), not the account's.
export function codexLine(line) {
  let o;
  try { o = JSON.parse(line); } catch { return null; }
  const rl = o?.payload?.rate_limits;
  if (!rl || typeof rl !== "object") return null;
  const at = Date.parse(o.timestamp);
  const ws = [rl.primary, rl.secondary].filter((x) => x && typeof x.used_percent === "number" && typeof x.resets_at === "number" && x.window_minutes > 0)
    .map((x) => ({ pct: x.used_percent, resets: x.resets_at * 1000, windowMs: x.window_minutes * 60_000 }));
  const own = (typeof rl.limit_name === "string" && rl.limit_name !== "") || (typeof rl.limit_id === "string" && rl.limit_id !== "codex");
  return { at: Number.isFinite(at) ? at : null, week: ws.find((x) => x.windowMs === WEEK_MS) ?? null, short: ws.find((x) => x.windowMs < DAY_MS) ?? null, own };
}

// The newest reading of a session file's last rate_limits lines, copies of another thread's
// history and a model's own limits left out, as the collector leaves them out. → codexLine's, or null
export function codexLast(text) {
  const xs = String(text ?? "").split("\n").map((x) => (x.trim() ? codexLine(x) : null)).filter(Boolean);
  const near = (i, j) => j >= 0 && j < xs.length && xs[i].at !== null && xs[j].at !== null && Math.abs(xs[i].at - xs[j].at) <= BURST_MS;
  for (let i = xs.length - 1; i >= 0; i--) if (!xs[i].own && !near(i, i - 1) && !near(i, i + 1)) return xs[i];
  return null;
}

// The widget's Codex reading of one window kind (the week, the short one), from the newest session
// file's and the dialog's ({ at, r: { pct, resets } }), with what it keeps between polls (`keep`:
// { held, cut } or null). Of the same window the higher; a newer one RESET_POINTS or more under
// the older is held, and believed as a reset once a reading at least CONFIRM_MS after the held one
// is as low (a reading near the older in between lets it go); from then on, readings of that
// window from before the reset are left out. → { r, keep }
export function codexPick(a, b, keep) {
  let held = keep?.held ?? null, cut = keep?.cut ?? null;
  const same = (x, y) => Math.abs(x.resets - y.resets) <= JITTER;
  const live = (x) => (x?.r && !(cut && same(x.r, cut) && (x.at ?? 0) < cut.at) ? x : null);
  const A = live(a), B = live(b);
  const done = (x) => ({ r: x?.r ?? null, keep: { held, cut } });
  if (!A || !B) return done(A ?? B);
  const [older, newer] = (A.at ?? 0) >= (B.at ?? 0) ? [B, A] : [A, B];
  if (!same(A.r, B.r)) return done(newer);
  if (newer.r.pct > older.r.pct - RESET_POINTS) {
    held = null;
    return done(newer.r.pct >= older.r.pct ? newer : older);
  }
  if (held && same(held, newer.r) && (newer.at ?? 0) - held.at >= CONFIRM_MS) {
    cut = { resets: newer.r.resets, at: held.at };
    held = null;
    return done(newer);
  }
  if (!held || !same(held, newer.r)) held = { resets: newer.r.resets, at: newer.at ?? 0 };
  return done(older);
}

// Recent accepted readings for the widget's weekly burst, from its polls and the collector.
// A confirmed restart can keep the same reset date. Its first lower reading starts a new series.
export function sampledCodexWeek(week, at, sources, cut) {
  if (!week || !Number.isFinite(at)) return week;
  const same = (x) => x && Math.abs(x.resets - week.resets) <= JITTER;
  const since = Math.max(at - BURN_KEEP_MS, same(cut) ? cut.at : 0);
  const points = new Map();
  for (const source of sources) {
    if (!same(source)) continue;
    for (const [time, pct] of source.samples ?? []) {
      if (time >= since && time <= at && pct <= week.pct) points.set(time, pct);
    }
  }
  points.set(at, week.pct);
  return { ...week, at, samples: [...points].sort((a, b) => a[0] - b[0]) };
}

// One limit. `windowMs`: its window. Weeks are measured in usable hours, as the statusline does;
// a shorter window (five hours) by the clock. → null when there is no reading of this window.
export function limitBlock(pct, resets, windowMs, now) {
  if (pct == null || !resets || resets <= now) return null;
  const start = resets - windowMs;
  let even, p;
  if (windowMs >= DAY_MS) {
    const total = usableMsBetween(start, resets);
    even = total > 0 ? 100 * usableMsBetween(start, Math.min(now, resets)) / total : 0;
    p = pace(pct, resets, now, windowMs);
  } else {
    even = 100 * Math.max(0, Math.min(1, (now - start) / windowMs));
    const elapsed = Math.max(now - start, windowMs / 10);
    const projected = pct * windowMs / elapsed;
    const runsOutAt = pct < 100 && projected > 100 ? now + (100 - pct) * elapsed / pct : null;
    p = pct >= 100 ? { state: "out" } : { state: "ok", projected, runsOutAt: runsOutAt && runsOutAt < resets ? runsOutAt : null, budgetPerDay: null };
  }
  const level = p ? gauge(p).level : "ok";
  return { pct, resets, start, even, diff: Math.round(pct - even), level, pace: p };
}

// "高于匀速 17 个百分点", "低于匀速 36 个百分点", "与匀速持平" (within one point).
export function paceWords(b) {
  const d = b.diff;
  if (Math.abs(d) <= 1) return "与匀速持平";
  const n = Math.abs(d);
  return d > 0 ? `高于匀速 ${n} 个百分点` : `低于匀速 ${n} 个百分点`;
}

// The week's average per usable day, with the statusline's floor of one usable day.
export function perDay(pct, resets, now) {
  const start = resets - WEEK_MS;
  const elapsed = Math.min(usableMsBetween(start, resets), Math.max(usableMsBetween(start, now), USABLE_DAY_MS));
  return elapsed > 0 ? pct * USABLE_DAY_MS / elapsed : 0;
}
// True while that floor holds: less than one usable day of the week has gone by.
export function firstDay(resets, now) {
  return usableMsBetween(resets - WEEK_MS, now) < USABLE_DAY_MS;
}

// How bad a block is, as [rank, projection]: dry 3, runs dry before its reset 2, tight 1, ok 0.
export function danger(b) {
  const p = b?.pace;
  if (!p) return [-1, 0];
  if (p.state === "out") return [3, 1000];
  if (p.runsOutAt) return [2, p.projected];
  return [b.level === "tight" ? 1 : 0, p.projected ?? b.pct];
}
// Blocks (or anything with a `block`), the most in danger first; the order is kept between equals.
export function byDanger(list, get = (x) => x.block ?? x) {
  return list.map((x, i) => [x, danger(get(x)), i]).sort((a, b) => b[1][0] - a[1][0] || b[1][1] - a[1][1] || a[2] - b[2]).map(([x]) => x);
}

// One weekly ruler's forecast, using the same recent pace as its chart. "Pace" is the ruler's even
// line only ("高于匀速 3 个百分点"): the projection is said as "预计用到", because in the week's first
// usable day perDay() counts what was used as a whole day, and the projection can be far under
// 100% while the ruler is over its even line. The second line then says so.
export function verdict(name, b, burst, now) {
  if (b.pace.state === "out") {
    return { one: `${name} 周额度已用完。`, two: `${dayWord(b.resets, now)} ${clock(b.resets)} 恢复，还有 ${dur(b.resets - now)}。` };
  }
  const p = b.pace;
  let detail;
  if (burst) {
    const time = shortWhen(burst.runsOutAt, now).replace(/^今天 /, "");
    detail = `近 1 小时 ${formatRate(burst.perHour)}%/h，照此速度 ${time} 用完。`;
  } else {
    const rate = formatRate(perDay(b.pct, b.resets, now));
    detail = firstDay(b.resets, now) ? `目前已用 ${rate}%，按一整天计。` : `每天用 ${rate}%。`;
    if (p.budgetPerDay != null) {
      const budget = formatBudget(p.budgetPerDay);
      detail += b.level === "ok" ? `每天不超过 ${budget}% 就够用。` : `每天要控制在 ${budget}% 以内才够用。`;
    }
  }
  if (p.runsOutAt) {
    const r = dryAt(p.runsOutAt);
    return { one: `${name} 预计${shortWhen(r, now)} 左右用完。`, two: `比重置早 ${dur(b.resets - r)}。${detail}` };
  }
  return { one: `${name} 预计用到 ${Math.round(p.projected)}%。`, two: detail };
}

// "周五约 11:30": a run-out time, said to the half hour (dryAt) with its day.
function dryWords(ms, now) {
  const [day, time] = shortWhen(ms, now).split(" ");
  return `${day}约 ${time}`;
}

// The sidebar widget's words, short enough for its footer: "周五约 11:30 用完", "偏紧：预计用到
// 97%", "预计用到 86%", "周日 06:00 恢复" (dry until then).
export function short(b, now) {
  if (!b) return "暂无数据";
  const p = b.pace;
  if (p?.state === "out") return `${shortWhen(b.resets, now)} 恢复`;
  if (p?.runsOutAt) return `${dryWords(dryAt(p.runsOutAt), now)} 用完`;
  if (b.level === "tight") return `偏紧：预计用到 ${Math.round(p.projected)}%`;
  return `预计用到 ${Math.round(p?.projected ?? b.pct)}%`;
}

const WIDGET_AGENTS = ["claude", "codex", "gemini", "agy3p"];
const WIDGET_NAMES = { claude: "Claude", codex: "Codex", gemini: "Gemini", agy3p: "AGY 3P" };
// A reading older than this is said as its time, and drawn dim.
const STALE_MS = 6 * HOUR_MS;

// When a window resets, for the widget's tooltips: "今天 15:00 重置（还有 4 小时）". A window
// already dry says it in its words ("今天 15:00 恢复"): then null.
export function resetWords(b, now) {
  if (!b?.resets || b.pace?.state === "out") return null;
  return `${shortWhen(b.resets, now)} 重置（还有 ${dur(b.resets - now)}）`;
}

// The sidebar widget's rows, one per agent in sidebar order, by `modes` ({ agent: mode }, each
// "auto" when missing): "auto" speaks for the agent's most urgent window; "5h" and "week" for that
// window, a row with no reading (`missing`) when there is none, and a `warn` when the other window
// runs dry before its reset; "both" is one row with both windows as `parts` (the short one first);
// "off" leaves the agent out. `primary`: the most urgent window shown (a part's row has it too).
// Each window: { key, agent, kind ("week" | "5h"), tag, label, weekly, pct, even, level, old,
// words, reset (resetWords), rate, missing }.
export function widgetRows(claude, codex, now, extra = {}, modes = {}) {
  const windows = {
    claude: [claude, claude?.fiveHour, 5 * HOUR_MS],
    codex: [codex?.week, codex?.short, codex?.short?.windowMs ?? 5 * HOUR_MS],
    gemini: [extra?.gemini, extra?.gemini?.fiveHour, 5 * HOUR_MS],
    agy3p: [extra?.agy3p, extra?.agy3p?.fiveHour, 5 * HOUR_MS],
  };
  const rows = [];
  const blocks = new Map();
  for (const agent of WIDGET_AGENTS) {
    const mode = modes?.[agent] ?? "auto";
    if (mode === "off") continue;
    const [week, five, fiveMs] = windows[agent];
    const reading = agent === "codex" ? null : (week ?? five);
    const staleAt = reading?.at ?? null;
    const stale = staleAt != null && now - staleAt > STALE_MS;
    const make = (kind, x, windowMs) => {
      const weekly = kind === "week";
      const tag = windowTag(windowMs);
      const e = { key: `${agent}:${kind}`, agent, kind, tag, label: `${WIDGET_NAMES[agent]} ${tag}`, weekly };
      const b = x ? limitBlock(x.pct, x.resets, windowMs, now) : null;
      if (!b) return { ...e, pct: null, even: null, level: "none", old: false, missing: true, rate: null, reset: null, words: `暂无${weekly ? "周额度" : ` ${tag} 额度`}数据` };
      const bu = weekly && !stale ? burn(x, x.at ?? now, now) : null;
      const out = { ...e, pct: Math.round(b.pct), even: Math.round(b.even * 2) / 2, level: b.level, old: stale, missing: false,
        words: stale ? `截至${WEEKDAYS[new Date(staleAt).getDay()]} ${clock(staleAt)}` : short(b, now),
        reset: resetWords(b, now), rate: bu ? `${formatRate(bu.perHour)}%/h` : null };
      blocks.set(out, b);
      return out;
    };
    const w = make("week", week, WEEK_MS), f = make("5h", five, fiveMs);
    const have = [w, f].filter((x) => !x.missing);
    if (mode === "both") {
      rows.push({ key: `${agent}:both`, agent, kind: "both", label: WIDGET_NAMES[agent], parts: [f, w], old: stale, missing: !have.length });
    } else if (mode === "5h" || mode === "week") {
      const [row, other] = mode === "5h" ? [f, w] : [w, f];
      if (!other.missing && !other.old && danger(blocks.get(other))[0] >= 2) row.warn = { key: other.key, agent, kind: other.kind, tag: other.tag, label: other.label, level: other.level, pct: other.pct, words: other.words, reset: other.reset };
      rows.push(row);
    } else if (have.length) {
      rows.push(byDanger(have, (x) => blocks.get(x))[0]);
    }
  }
  const shown = rows.flatMap((r) => r.parts ?? [r]).filter((x) => !x.missing);
  const top = byDanger(shown, (x) => blocks.get(x))[0] ?? null;
  for (const r of rows) {
    for (const x of r.parts ?? []) x.primary = x === top;
    r.primary = r === top || Boolean(r.parts?.includes(top));
    if (r.parts) {
      const worst = byDanger(r.parts.filter((x) => !x.missing), (x) => blocks.get(x))[0] ?? null;
      Object.assign(r, { pct: worst?.pct ?? null, level: worst?.level ?? "none", words: worst?.words ?? "暂无数据", rate: r.parts[1].rate, worst: worst?.key ?? null });
    }
  }
  return rows;
}

// The widget's windows, a "both" row's parts in its place.
export function widgetEntries(rows) {
  return rows.flatMap((r) => r.parts ?? [r]);
}

// The footer previews the pointed-at window (by key, or the first of an agent's) and returns to
// the account summary on pointer exit: "都够用" / "全部够用" while every window shown (with a
// reading) is fine and no hidden one runs dry; else the most urgent window shown, or a hidden
// window that runs dry (`warn`) when nothing shown is as bad.
export function widgetForecast(rows, hovered) {
  const all = widgetEntries(rows);
  const pointed = hovered ? all.find((x) => x.key === hovered) ?? all.find((x) => x.agent === hovered) : null;
  if (pointed) return pointed;
  const shown = all.filter((x) => !x.missing);
  const warns = all.filter((x) => x.warn).map((x) => ({ ...x.warn, primary: false, old: false, missing: false, rate: null }));
  if (!warns.length && shown.length >= 2 && shown.every((x) => !x.old && x.level === "ok" && !x.rate)) {
    return { agent: null, level: "ok", words: shown.length === 2 ? "都够用" : "全部够用" };
  }
  // Dry, then runs dry before its reset, then tight: a hidden window only when worse than the shown.
  // A reading that is out of date ranks below any current one.
  const rank = (x) => (x?.old ? -1 : ({ out: 3, over: 2, tight: 1, ok: 0 })[x?.level] ?? -1);
  const top = shown.find((x) => x.primary);
  const warn = warns.reduce((a, w) => (rank(w) > rank(a) ? w : a), null);
  if (warn && (!top || rank(warn) > rank(top))) return warn;
  return top ?? all[0] ?? { agent: null, level: "none", words: "暂无数据" };
}

// Theme color of a level.
export function levelColor(level, t) {
  return level === "ok" ? t.ansi2 : level === "tight" ? t.ansi3 : level === "none" ? t.dim : t.ansi1;
}

export { HOUR_MS };
