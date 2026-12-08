// Changed by Cloudac7 from the agent-usage mod of Herdr Power Tools (Apache-2.0, Copyright 2026 Stefano Ginella): see agent-usage/NOTICE.
// The glance of the limits: the sidebar widget (props `{ role: "side" }`). A click on it opens
// the dialog; a right click, or its gear, opens the widget's menu (props `{ role: "menu" }`,
// WidgetMenu), where each agent's window is chosen.
//
// They never run a collection. Every TICK, while Herdr is the active app, they run the collector's
// limits step for Claude (`collect.mjs --limits`: the statusline's cache file, a few hundred
// bytes, and limits.json, so the widget believes what the dialog does, a reset of the limit
// too); without node, they read the cache file and its age themselves. Every CODEX_EVERY, one
// small `sh` (CODEX_READ) prints the last rate_limits lines of the newest Codex session files, and
// without one the dialog's snapshot stands in. Every dashboard collection publishes its limits
// to the widget. Its refresh button reads every agent shown immediately using the same light poll.
//
// Each agent has a row for the window chosen for it (prefs.js `widget`: auto, the most urgent of
// its two; 5h; week; both, side by side; off). Hovering a window previews its forecast in the
// shared footer, and its tooltip adds when it resets. The rail keeps icons and percentages, with
// the full reading on hover.

import { div, image, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { readTextFile, exec, home, appHome, theme, settings, layout, run, checking, agents, shared, setShared, props, closeOverlay, openOverlay, window as app } from "herdr";
import { fromCache, codexLast, codexPick, sampledCodexWeek, widgetRows, widgetForecast, levelColor } from "./limits.js";
import { WEEK_MS } from "./pace.js";
import { PREFS_KEY, DIALOG_KEY, AGENT_LIST, WIDGET_MODES, WIDGET_MODE_LABELS, normalizePrefs, widgetModes, setWidgetMode } from "./prefs.js";

const CACHE = () => `${home()}/.claude/statusline/.usage-cache.json`;
const COLLECT = () => `${appHome()}/mods/agent-usage/collect.mjs`;
// The limits step waits for the state folder's lock while a collection holds it (up to 15 s)
// or for `agy usage --json` to answer on a cold start (up to 25 s).
const LIMITS_TIMEOUT = 30_000;
const SNAPSHOT = () => `${home()}/.local/state/herdr-usage/view.json`;
const CODEX_SESSIONS = () => `${home()}/.codex/sessions`;
const DASHBOARD_LIMITS = "agent-usage.limits";
const TICK = 60_000;
const CODEX_EVERY = 5 * 60_000;
const AGY_EVERY = 5 * 60_000;
// The newest five Codex session files of the last two day folders (<year>/<month>/<day>), newest
// first: the last lines of each one's tail with a reading, then a line "--". The newest file with a
// reading (codexLast: the newest that is no copy and the account's own) is the one believed: the
// newest file alone can be a session that has no reading yet. The folder is the script's argument,
// never part of its text.
const CODEX_READ = `cd "$1" 2>/dev/null || exit 0
set --
for d in $(ls -d [0-9]*/[0-9]*/[0-9]* 2>/dev/null | sort | tail -n 2); do
  for f in "$d"/*.jsonl; do [ -f "$f" ] && set -- "$@" "$f"; done
done
[ $# -gt 0 ] || exit 0
ls -1t "$@" | head -n 5 | while IFS= read -r f; do
  tail -c 524288 "$f" | grep '"rate_limits":{' | tail -n 8
  echo "--"
done`;
const MONO = () => settings()?.font_family ?? "JetBrains Mono";
// The agents' own icons, from the app's home (gemini.svg is a monochrome glyph).
export const ICON = { claude: "icons/claude.svg", codex: "icons/codex.svg", gemini: "icons/gemini.svg", agy3p: "icons/antigravity.svg" };
export const agentIcon = (agent, size) => (
  agent === "gemini"
    ? svg(ICON.gemini).size(size).flex_none().text_color("#9b87f5")
    : image(ICON[agent] ?? ICON.claude).w(size).h(size).flex_none()
);
const NAMES = { claude: "Claude", codex: "Codex", gemini: "Gemini", agy3p: "AGY 3P" };
const MENU_W = 326, MENU_H = 244;
// The space between the widget's bars, by how many rows it has: as much as the layout's 92 px
// block leaves (13 px a row, the forecast line 18 px and 2 px more above it). Four rows fit at 4.
const BAR_GAP = { 2: 8, 3: 7, 4: 4 };

function find(node, id) {
  if (node?.id === id) return node;
  for (const child of node?.children ?? []) { const f = find(child, id); if (f) return f; }
  return null;
}
// The sidebar's rail goes by its width, as in spaces-sidebar.
const sidebarWidth = () => find(layout(), "sidebar")?.size?.px ?? Infinity;

// The newest reading of CODEX_READ's answer: the first file, newest first, with one.
export function codexNewest(text) {
  for (const chunk of String(text ?? "").split(/^--$/m)) {
    const r = codexLast(chunk);
    if (r) return r;
  }
  return null;
}

function snapshotCodex(s) {
  const w = s?.weeks?.codex;
  const lx = s?.codex;
  const sh = [lx?.primary, lx?.secondary].find((x) => x && x.pct != null && x.resets && x.windowMinutes && x.windowMinutes < 1440);
  return {
    at: lx?.at ?? null,
    week: w && !w.none ? { pct: w.pct, resets: w.end, windowMs: WEEK_MS, samples: w.samples ?? [], at: w.at } : null,
    short: sh ? { pct: sh.pct, resets: sh.resets, windowMs: sh.windowMinutes * 60_000 } : null,
  };
}

function snapshotWeek(w) {
  if (!w || w.at == null) return null;
  return { at: w.at, pct: w.pct ?? null, resets: w.end ?? null, samples: w.samples ?? [], fiveHour: w.fiveHour ?? null };
}

export function publishLimits(s) {
  if ((shared(DASHBOARD_LIMITS)?.at ?? 0) >= s.at) return;
  setShared(DASHBOARD_LIMITS, {
    at: s.at,
    claude: snapshotWeek(s.weeks?.claude),
    codex: snapshotCodex(s),
    gemini: snapshotWeek(s.weeks?.gemini),
    agy3p: snapshotWeek(s.weeks?.agy3p),
  });
}

// "周额度" / "5h 额度": a window named on its own.
const windowName = (tag) => (tag === "周" ? "周额度" : `${tag} 额度`);

// The widget's menu, where each agent's window is chosen. It stays open for more than one choice;
// a click beside it or Esc closes it.
export function openWidgetMenu() {
  openOverlay({ mod: "agent-usage", kind: "popup", width: MENU_W, height: MENU_H, props: { role: "menu" } });
}

export class WidgetMenu {
  init(_cx) {
    // Kept: after an `await`, props() may answer for another copy.
    this.overlay = props()?.overlay ?? null;
  }

  set(next) { setShared(PREFS_KEY, normalizePrefs(next)); }

  // The dialog, with Display settings showing: opened as mod.json's overlay is, never toggled
  // (mod.open again closes it). One already open is closed first, so there is one.
  more() {
    const open = shared(DIALOG_KEY);
    if (this.overlay) closeOverlay(this.overlay);
    if (typeof open === "string" && open) closeOverlay(open);
    openOverlay({ mod: "agent-usage", kind: "dialog", width: 1280, height: 0.93, props: { showPrefs: true } });
  }

  render(_cx) {
    const t = theme();
    const raw = shared(PREFS_KEY);
    const p = normalizePrefs(raw);
    const off = AGENT_LIST.filter((a) => !p.agents[a]);
    // An agent that is off keeps its choice: it shows dim, and comes back with the agent.
    const seg = (a, mode) => {
      const on = p.widget[a] === mode;
      return div().id(`usage-menu-${a}-${mode}`).px(7).py(2).cursor_pointer().whitespace_nowrap()
        .when(mode !== WIDGET_MODES[0], (d) => d.border_l(1).border_color(t.border))
        .when(on, (d) => d.bg(t.selected).text_color(t.foreground))
        .when(!on, (d) => d.text_color(t.muted).hover((st) => st.bg(t.hover).text_color(t.foreground)))
        .on_click((_e, cx) => { cx.stop_propagation(); this.set(setWidgetMode(raw, a, mode)); })
        .child(WIDGET_MODE_LABELS[mode]);
    };
    const row = (a) => h_flex().h(26).gap(6).items_center().when(!p.agents[a], (d) => d.opacity(0.55))
      .child(h_flex().w(72).flex_none().gap(5).items_center().text_color(p.agents[a] ? t.foreground : t.dim)
        .child(agentIcon(a, 12)).child(div().truncate().child(NAMES[a])))
      .child(h_flex().flex_none().rounded(5).border(1).border_color(t.border).overflow_hidden()
        .children(WIDGET_MODES.map((m) => seg(a, m))));
    const reset = div().id("usage-menu-reset").px(6).py(1).rounded(4).cursor_pointer().text_size(11.5).font_weight(400).text_color(t.muted)
      .hover((st) => st.bg(t.hover).text_color(t.foreground))
      .tooltip("挂件里每个 agent 都改回“自动”")
      .on_click((_e, cx) => { cx.stop_propagation(); this.set({ ...p, widget: Object.fromEntries(AGENT_LIST.map((a) => [a, "auto"])) }); })
      .child("全部自动");
    const hint = ["自动：显示两个窗口里更紧张的那个。"];
    if (off.length) hint.push(`${off.map((a) => NAMES[a]).join("、")} 已在显示设置里关闭；选“隐藏”以外的选项会同时把它打开。`);
    return v_flex().size_full().px(12).pt(10).pb(8).bg(t.popover).text_size(12).text_color(t.foreground)
      .child(h_flex().items_center().mb(6).child(div().flex_1().text_size(12.5).font_semibold().child("挂件显示")).child(reset))
      .children(AGENT_LIST.map(row))
      .child(v_flex().mt(6).text_size(11).line_height(1.45).text_color(t.dim).children(hint.map((h) => div().child(h))))
      .child(div().id("usage-menu-more").mt(6).pt(6).border_t(1).border_color(t.border).cursor_pointer().text_color(t.muted)
        .hover((st) => st.text_color(t.foreground))
        .on_click((_e, cx) => { cx.stop_propagation(); this.more(); })
        .child("更多显示设置…"));
  }
}

export default class Glance {
  init(cx, role) {
    this.role = role;
    this.reading = null;   // Claude's limits and the time of their reading
    this.codex = null;     // { week, short }: the session file's or the snapshot's, by codexPick
    this.codexKeep = { week: null, short: null }; // codexPick's held readings and resets, by kind
    this.codexAt = 0;
    this.gemini = null;    // Antigravity Gemini Models limits
    this.agy3p = null;     // Antigravity Claude & GPT (3P) limits
    this.agyAt = 0;
    this.dashboardAt = 0;
    this.pollId = 0;
    this.refreshing = false;
    this.sig = null;
    this.modesSig = null;
    this.pollWanted = false; // the choices changed: read the agents shown now at the next second
    this.hoverKey = null;  // the window under the pointer: "claude:5h", …
    this.shown = null;     // what render() draws: widgetRows()
    if (checking()) return;
    cx.spawn(async (cx) => { await this.look(cx, true); });
    cx.timer.every(TICK, (cx) => {
      if (app()?.active === false) return;
      cx.spawn(async (cx) => this.look(cx, false));
    });
    cx.timer.every(1_000, (cx) => {
      if (!this.pollWanted || this.refreshing) return;
      this.pollWanted = false;
      cx.spawn(async (cx) => this.look(cx, true));
    });
  }

  modes() {
    return widgetModes(shared(PREFS_KEY));
  }

  syncDashboard(now) {
    const update = shared(DASHBOARD_LIMITS);
    if (!update || update.at <= this.dashboardAt) return false;
    this.dashboardAt = update.at;
    this.reading = update.claude;
    this.codex = update.codex;
    this.gemini = update.gemini ?? null;
    this.agy3p = update.agy3p ?? null;
    this.codexAt = update.at;
    this.agyAt = update.at;
    return this.updateShown(now);
  }

  async look(cx, forceOthers, manual = false) {
    if (this.refreshing) return;
    const id = ++this.pollId;
    if (manual) {
      this.refreshing = true;
      cx.notify();
    }
    const now = Date.now();
    if (this.syncDashboard(now)) cx.notify();
    const dashboardAt = this.dashboardAt;
    try {
      const m = this.modes();
      const shown = (a) => m[a] !== "off";
      const checkCodex = shown("codex") && (forceOthers || now - this.codexAt >= CODEX_EVERY);
      const checkAgy = (shown("gemini") || shown("agy3p")) && (forceOthers || now - this.agyAt >= AGY_EVERY);
      const [local, codex, agy] = await Promise.all([
        shown("claude") ? this.readClaude() : this.reading,
        checkCodex ? this.readCodex() : this.codex,
        checkAgy ? this.readAgy() : { gemini: this.gemini, agy3p: this.agy3p },
      ]);
      if (this.syncDashboard(Date.now())) cx.notify();
      // A dashboard collection or a manual refresh can finish while a poll is in flight.
      if (id !== this.pollId || dashboardAt !== this.dashboardAt) return;
      const collected = shared(DASHBOARD_LIMITS)?.claude;
      // The limits step's reading is the newest of the collector's rule: it stands. Read from the
      // file alone, the local stat only has whole seconds: keep the collected peak for the same week.
      if (local?.checked) this.reading = local;
      else if (local && (local.at == null || local.at + 999 >= (collected?.at ?? 0))) {
        if (local.pct != null && collected?.pct != null && local.resets === collected.resets) local.pct = Math.max(local.pct, collected.pct);
        this.reading = local;
      } else this.reading = collected ?? null;
      this.codex = codex;
      this.gemini = agy.gemini;
      this.agy3p = agy.agy3p;
      if (checkCodex) this.codexAt = now;
      if (checkAgy) this.agyAt = now;
      if (this.updateShown(Date.now())) cx.notify();
    } finally {
      if (manual) {
        this.refreshing = false;
        cx.notify();
      }
    }
  }

  updateShown(now) {
    const m = this.modes();
    this.modesSig = JSON.stringify(m);
    const shown = widgetRows(this.reading, this.codex, now, { gemini: this.gemini, agy3p: this.agy3p }, m);
    const sig = JSON.stringify(shown);
    if (sig === this.sig) return false;
    this.sig = sig;
    this.shown = shown;
    return true;
  }

  // Claude's reading: the collector's limits step, else the cache file alone (the highest of the
  // window, fromCache). A five-hour reading stands without a weekly one (`pct` null).
  async readClaude() {
    try {
      const r = await exec("node", [COLLECT(), "--limits"], { timeout: LIMITS_TIMEOUT });
      const c = r.code === 0 ? JSON.parse(r.stdout)?.limits?.claude : undefined;
      if (c === null) return null;
      if (c && typeof c === "object") {
        const w = c.week && c.week.pct != null ? c.week : null;
        if (!w && !c.fiveHour) return null;
        return { pct: w?.pct ?? null, resets: w?.resets ?? null, samples: w?.samples ?? [], fiveHour: c.fiveHour ?? null, at: c.at ?? null, checked: true };
      }
    } catch {}
    let reading, at = null;
    try { reading = fromCache(await readTextFile(CACHE())); } catch {}
    if (!reading) return null;
    try {
      const mac = app()?.platform !== "linux";
      const r = await exec("stat", mac ? ["-f", "%m", CACHE()] : ["-c", "%Y", CACHE()], { timeout: 5000 });
      const s = Number(r.stdout.trim());
      if (r.code === 0 && Number.isFinite(s)) at = s * 1000;
    } catch {}
    return { ...reading, at };
  }

  // Codex's reading: the newest session files' or the snapshot's, per window kind (codexPick).
  async readCodex() {
    let file = null, snap = shared(DASHBOARD_LIMITS)?.codex ?? null;
    try {
      const r = await exec("sh", ["-c", CODEX_READ, "sh", CODEX_SESSIONS()], { timeout: 5000 });
      if (r.code === 0 && r.stdout.trim()) file = codexNewest(r.stdout);
    } catch {}
    if (!snap) {
      try { snap = snapshotCodex(JSON.parse(await readTextFile(SNAPSHOT()) ?? "null")); } catch {}
    }
    if (!file && !snap) return null;
    const pick = (k) => {
      const x = codexPick(file && { at: file.at, r: file[k] }, snap && { at: snap.at, r: snap[k] }, this.codexKeep[k]);
      this.codexKeep[k] = x.keep;
      if (k !== "week" || !x.r) return x.r;
      const at = x.r === file?.week ? file.at : snap?.at;
      return sampledCodexWeek(x.r, at, [snap?.week, this.codex?.week], x.keep?.cut);
    };
    return { week: pick("week"), short: pick("short") };
  }

  // Antigravity (Gemini + 3P) limits via `collect.mjs --limits-agy`, falling back to snapshot.
  async readAgy() {
    const unpack = (c) => {
      if (!c || typeof c !== "object") return null;
      const w = c.week;
      if (!w && !c.fiveHour) return null;
      return { pct: w?.pct ?? null, resets: w?.resets ?? null, samples: w?.samples ?? [], fiveHour: c.fiveHour ?? null, at: c.at ?? null };
    };
    try {
      const r = await exec("node", [COLLECT(), "--limits-agy"], { timeout: LIMITS_TIMEOUT });
      const lims = r.code === 0 ? JSON.parse(r.stdout)?.limits : null;
      if (lims && (lims.gemini || lims.agy3p)) {
        return { gemini: unpack(lims.gemini), agy3p: unpack(lims.agy3p) };
      }
    } catch {}
    const d = shared(DASHBOARD_LIMITS);
    if (d?.gemini || d?.agy3p) return { gemini: d.gemini ?? null, agy3p: d.agy3p ?? null };
    try {
      const s = JSON.parse(await readTextFile(SNAPSHOT()) ?? "null");
      return { gemini: snapshotWeek(s?.weeks?.gemini), agy3p: snapshotWeek(s?.weeks?.agy3p) };
    } catch {}
    return { gemini: this.gemini, agy3p: this.agy3p };
  }

  render(_cx) {
    const now = Date.now();
    this.syncDashboard(now);
    if (JSON.stringify(this.modes()) !== this.modesSig) {
      // A choice changed (here, in the menu or in the dialog): show it now, and read the agents
      // shown now at the next second.
      if (this.modesSig !== null) this.pollWanted = true;
      this.updateShown(now);
    }
    const rows = this.shown ?? [];
    const t = theme(), width = sidebarWidth();
    return width < 160
      ? v_flex().size_full().items_center().pb(2).child(this.rail(t, rows)).child(this.buttons(t))
      : this.side(t, rows, width);
  }

  open() { run("mod.open", { name: "agent-usage" }); }

  hover(key, over, cx) {
    if (!over && this.hoverKey !== key) return;
    this.hoverKey = over ? key : null;
    cx.notify();
  }

  refreshButton(t) {
    const b = div().id("usage-refresh").size(18).flex_none().flex().items_center().justify_center().rounded(4).text_color(t.muted)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        if (!this.refreshing) cx.spawn(async (cx) => this.look(cx, true, true));
      });
    if (this.refreshing) return b.tooltip("正在刷新").child(svg("mods/workspace-chrome/spinner.svg").size(12).spin(900));
    return b.cursor_pointer().hover((st) => st.bg(t.hover).text_color(t.foreground))
      .tooltip("刷新额度").child(svg("mods/agent-usage/refresh.svg").size(12));
  }

  menuButton(t) {
    return div().id("usage-menu").size(18).flex_none().flex().items_center().justify_center().rounded(4).text_color(t.muted)
      .cursor_pointer().hover((st) => st.bg(t.hover).text_color(t.foreground))
      .tooltip("挂件显示设置（也可右键挂件）")
      .on_click((_e, cx) => { cx.stop_propagation(); openWidgetMenu(); })
      .child(svg("mods/workspace-chrome/settings.svg").size(12));
  }

  // The menu's gear and the refresh button, side by side.
  buttons(t) {
    return h_flex().flex_none().gap(2).items_center().child(this.menuButton(t)).child(this.refreshButton(t));
  }

  track(t, x, h, tickH) {
    if (x.missing) return div().w_full().h(h).flex_none().rounded(h / 2).bg(t.hover);
    const color = x.old ? t.dim : levelColor(x.level, t);
    return div().relative().w_full().h(h).flex_none().rounded(h / 2).bg(t.hover)
      .child(div().absolute().left(0).top(0).h_full().w(`${Math.max(0, Math.min(100, x.pct))}%`).rounded(h / 2).bg(color))
      .when(tickH > 0, (d) => d.child(div().absolute().left(`${Math.max(0, Math.min(100, x.even))}%`).top((h - tickH) / 2).w(2).h(tickH).ml(-1).bg(x.old ? t.dim : t.foreground)));
  }

  pctText(x) { return x.missing ? "—" : `${x.pct}%`; }

  warnText(w) { return `${windowName(w.tag)}：${w.words}`; }

  tip(x) {
    let main = x.missing ? x.words : `已用 ${x.pct}% · ${x.words}`;
    if (x.missing && x.agent === "codex" && x.kind === "5h") main += "（当前套餐可能没有这个额度）";
    return `${x.label} · ${main}${x.rate ? ` · 近 1 小时 ${x.rate}` : ""}${x.reset ? ` · ${x.reset}` : ""}${x.warn ? `\n${this.warnText(x.warn)}` : ""}`;
  }

  // The agent's icon; with a dot at its corner when the window not shown runs dry before its reset
  // (the bars stay lined up).
  badgeIcon(t, x, size = 12) {
    if (!x.warn) return agentIcon(x.agent, size);
    return div().relative().size(size).flex_none().child(agentIcon(x.agent, size))
      .child(div().absolute().top(-2).right(-3).size(6).rounded(3).bg(levelColor(x.warn.level, t)).border(1).border_color(t.chrome ?? t.background));
  }

  // The name and the window's tag: the name gives way first.
  nameTag(t, name, tag, dim) {
    return h_flex().min_w(0).gap(3).items_center().text_size(11.5).text_color(dim ? t.dim : t.muted)
      .child(div().min_w(0).truncate().child(name))
      .when(Boolean(tag), (d) => d.child(div().flex_none().child(tag)));
  }

  // One window's row: its label, its bar and its percentage. Its tooltip at any width: the
  // footer previews the forecast, and only the tooltip says when the window resets.
  singleRow(t, x, width, mono) {
    const dim = x.old || x.missing;
    return h_flex().id(`usage-row-${x.key}`).h(13).gap(width < 210 ? 4 : 8).items_center()
      .tooltip(this.tip(x))
      .on_hover((over, cx) => this.hover(x.key, over, cx))
      .child(h_flex().w(width < 210 ? 66 : 80).flex_none().gap(5).items_center()
        .child(this.badgeIcon(t, x))
        .child(this.nameTag(t, NAMES[x.agent], x.tag, dim)))
      .child(div().flex_1().min_w(0).child(this.track(t, x, 4, 8)))
      .child(div().w(32).flex_none().text_right().font_family(mono).text_size(12).font_semibold().text_color(dim ? t.dim : t.foreground).child(this.pctText(x)));
  }

  // A "both" row: the agent's name, then its short window and its week side by side. Under 250 px
  // of sidebar only their percentages, in their level's color; under 195 px only the more urgent.
  dualRow(t, r, width, mono) {
    const row = h_flex().id(`usage-row-${r.key}`).h(13).gap(width < 210 ? 4 : 8).items_center()
      .child(h_flex().w(width < 210 ? 52 : 58).flex_none().gap(5).items_center()
        .child(agentIcon(r.agent, 12))
        .child(this.nameTag(t, r.label, null, r.old || r.missing)));
    if (width < 250) {
      // One part alone (narrowest) says both windows in its tooltip, as the rail does.
      const one = width < 195;
      const part = (x) => div().id(`usage-part-${x.key}`).flex_none().whitespace_nowrap()
        .text_color(x.old || x.missing ? t.dim : levelColor(x.level, t))
        .tooltip(one ? r.parts.map((p) => this.tip(p)).join("\n") : this.tip(x)).on_hover((over, cx) => this.hover(x.key, over, cx))
        .child(`${x.tag} ${this.pctText(x)}`);
      const parts = one ? [r.parts.find((x) => x.key === r.worst) ?? r.parts[0]] : r.parts;
      return row.child(h_flex().flex_1().min_w(0).justify_end().gap(8).font_family(mono).text_size(11).font_semibold()
        .children(parts.map(part)));
    }
    const half = (x) => h_flex().id(`usage-part-${x.key}`).flex_1().min_w(0).gap(3).items_center()
      .tooltip(this.tip(x)).on_hover((over, cx) => this.hover(x.key, over, cx))
      .child(div().flex_none().text_size(10.5).text_color(t.dim).child(x.tag))
      .child(div().flex_1().min_w(0).child(this.track(t, x, 4, 0)))
      .child(div().w(30).flex_none().text_right().font_family(mono).text_size(11).font_semibold().text_color(x.old || x.missing ? t.dim : t.foreground).child(this.pctText(x)));
    return row.child(h_flex().flex_1().min_w(0).gap(6).child(half(r.parts[0])).child(half(r.parts[1])));
  }

  side(t, rows, width) {
    const el = v_flex().id("usage-side").size_full().px(16).justify_center().gap(4).cursor_pointer()
      .hover((st) => st.bg(t.hover)).on_click(() => this.open())
      .on_mouse_down("right", (_e, cx) => { cx.stop_propagation(); openWidgetMenu(); });
    if (!rows.length) {
      const all = Object.values(this.modes()).every((m) => m === "off");
      const p = normalizePrefs(shared(PREFS_KEY));
      const words = !AGENT_LIST.some((a) => p.agents[a]) ? "所有 agent 都已关闭" : all ? "挂件已全部隐藏" : "暂无数据";
      return el.child(h_flex().items_center()
        .child(div().flex_1().text_size(11.5).text_color(t.dim).child(words))
        .child(this.buttons(t)));
    }

    const mono = MONO();
    if (rows.length === 1 && !rows[0].parts) {
      const x = rows[0];
      const dim = x.old || x.missing;
      el.child(h_flex().id(`usage-row-${x.key}`).gap(5).items_center().tooltip(this.tip(x))
        .child(this.badgeIcon(t, x))
        .child(div().flex_1().min_w(0).child(this.nameTag(t, NAMES[x.agent], x.tag, dim)))
        .child(div().font_family(mono).text_size(13).font_semibold().text_color(dim ? t.dim : t.foreground).child(this.pctText(x))));
      el.child(this.track(t, x, 4, 8));
    } else if (rows.length === 1) {
      // One agent with both windows: a full row each, with its even-pace tick.
      el.gap(BAR_GAP[2]);
      for (const x of rows[0].parts) el.child(this.singleRow(t, x, width, mono));
    } else {
      el.gap(BAR_GAP[rows.length] ?? BAR_GAP[4]);
      for (const r of rows) el.child(r.parts ? this.dualRow(t, r, width, mono) : this.singleRow(t, r, width, mono));
    }

    const x = widgetForecast(rows, this.hoverKey);
    const color = x.old || x.missing ? t.dim : x.level === "ok" ? t.muted : levelColor(x.level, t);
    const footer = h_flex().id("usage-forecast").gap(6).items_center().text_size(11.5).when(rows.length > 1 || Boolean(rows[0].parts), (d) => d.mt(2))
      .tooltip(x.agent ? this.tip(x) : rows.flatMap((r) => r.parts ?? [r]).map((r) => this.tip(r)).join("\n"))
      .when(Boolean(x.agent), (d) => d.child(agentIcon(x.agent, 12)))
      .when(Boolean(x.tag), (d) => d.child(div().flex_none().ml(-3).text_color(t.dim).child(x.tag)))
      .child(div().flex_1().min_w(0).truncate().text_color(color).child(x.words));
    if (x.rate && width >= 250) footer.child(div().flex_none().font_family(mono).text_size(11).text_color(t.muted).child(x.rate));
    const working = agents().filter((a) => a.status === "working").length;
    if (working) footer.child(h_flex().flex_none().gap(3).items_center()
      .child(div().size(5).rounded(2.5).flex_none().bg(t.working).loop("opacity", { from: 0.25, to: 1, period: 1600 }))
      .child(div().flex_none().text_color(t.muted).child(String(working))));
    return el.child(footer.child(this.buttons(t)));
  }

  rail(t, rows) {
    const dense = rows.length >= 3;
    const el = v_flex().id("usage-rail").flex_1().w_full().items_center().justify_center().gap(dense ? 1 : 2).cursor_pointer()
      .hover((st) => st.bg(t.hover)).on_click(() => this.open())
      .on_mouse_down("right", (_e, cx) => { cx.stop_propagation(); openWidgetMenu(); });
    if (!rows.length) return el.child(div().text_size(11.5).text_color(t.dim).child("—"));
    for (const r of rows) {
      // A "both" row shows its more urgent window; its tooltip has both.
      const x = r.parts ? r.parts.find((p) => p.key === r.worst) ?? r.parts[0] : r;
      const tip = r.parts ? r.parts.map((p) => this.tip(p)).join("\n") : this.tip(x);
      // A hidden window that runs dry: the dot at the icon, as in the wide rows, and the tooltip.
      el.child(v_flex().id(`usage-rail-${r.key}`).items_center().tooltip(tip)
        .child(h_flex().gap(2).items_center().h(dense ? 12 : 14)
          .child(this.badgeIcon(t, x, dense ? 9 : 10))
          .child(div().font_family(MONO()).text_size(dense ? 10 : 10.5).font_semibold().text_color(x.old || x.missing ? t.dim : levelColor(x.level, t)).child(this.pctText(x))))
        .child(div().w(28).child(this.track(t, x, 2, 0))));
    }
    return el;
  }
}
