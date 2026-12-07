// User display preferences for agent-usage (persisted via Herdr shared state `agent-usage.prefs`).
// Pure JS so it runs under both gpui-shell and node tests (prefs.test.mjs).
//
//   agents   which agents appear at all (sidebar widget, verdicts, rulers, charts)
//   charts   which line charts (each agent's week and 5h) the dialog draws
//   widget   which window the sidebar widget shows for each agent: auto (the more urgent of the
//            two), 5h, week, both, or off (left out of the widget only)
//   rulers   which rulers the dialog shows: all, those whose chart is on (charts), or none (off)

export const PREFS_KEY = "agent-usage.prefs";
// Set (to Date.now()) by the widget's menu just before it opens the dialog: the dialog then opens
// with its Display panel showing.
// The open dialog's overlay id while it is open (null once closed), so the widget's menu can
// reopen it with Display settings showing instead of toggling it shut with mod.open.
export const DIALOG_KEY = "agent-usage.dialog";

export const AGENT_LIST = ["claude", "codex", "gemini", "agy3p"];

export const AGENT_LABELS = {
  claude: "Claude",
  codex: "Codex",
  gemini: "Gemini",
  agy3p: "AGY 3P",
};

export const CHART_SPECS = [
  { id: "codex:week",  agent: "codex",  kind: "week", label: "Codex 周额度",  pill: "Codex 周" },
  { id: "codex:5h",    agent: "codex",  kind: "5h",   label: "Codex 5 小时",  pill: "Codex 5h" },
  { id: "gemini:5h",   agent: "gemini", kind: "5h",   label: "Gemini 5 小时", pill: "Gemini 5h" },
  { id: "gemini:week", agent: "gemini", kind: "week", label: "Gemini 周额度", pill: "Gemini 周" },
  { id: "claude:5h",   agent: "claude", kind: "5h",   label: "Claude 5 小时", pill: "Claude 5h" },
  { id: "claude:week", agent: "claude", kind: "week", label: "Claude 周额度", pill: "Claude 周" },
  { id: "agy3p:5h",    agent: "agy3p",  kind: "5h",   label: "AGY 3P 5 小时", pill: "AGY 3P 5h" },
  { id: "agy3p:week",  agent: "agy3p",  kind: "week", label: "AGY 3P 周额度", pill: "AGY 3P 周" },
];

export const WIDGET_MODES = ["auto", "5h", "week", "both", "off"];
export const WIDGET_MODE_LABELS = { auto: "自动", "5h": "5h", week: "周", both: "两者", off: "隐藏" };
export const RULER_MODES = ["all", "charts", "off"];
export const RULER_MODE_LABELS = { all: "全部", charts: "跟随图表", off: "隐藏" };

export const DEFAULT_PREFS = {
  agents: {
    claude: true,
    codex: true,
    gemini: true,
    agy3p: false,
  },
  charts: {
    "codex:week": true,
    "codex:5h": false,
    "gemini:5h": true,
    "gemini:week": true,
    "claude:5h": true,
    "claude:week": true,
    "agy3p:5h": false,
    "agy3p:week": false,
  },
  widget: {
    claude: "auto",
    codex: "auto",
    gemini: "auto",
    agy3p: "auto",
  },
  rulers: "all",
};

const obj = (x) => (x && typeof x === "object" ? x : {});

// Every field present and valid; what is missing or unknown takes its default. Preferences saved
// before `widget` and `rulers` existed keep their agents and charts as they were.
export function normalizePrefs(raw) {
  const src = obj(raw);
  const srcAgents = obj(src.agents), srcCharts = obj(src.charts), srcWidget = obj(src.widget);
  const agents = {}, charts = {}, widget = {};
  for (const a of AGENT_LIST) {
    agents[a] = typeof srcAgents[a] === "boolean" ? srcAgents[a] : DEFAULT_PREFS.agents[a];
    widget[a] = WIDGET_MODES.includes(srcWidget[a]) ? srcWidget[a] : DEFAULT_PREFS.widget[a];
  }
  for (const c of CHART_SPECS) {
    charts[c.id] = typeof srcCharts[c.id] === "boolean" ? srcCharts[c.id] : DEFAULT_PREFS.charts[c.id];
  }
  const rulers = RULER_MODES.includes(src.rulers) ? src.rulers : DEFAULT_PREFS.rulers;
  return { agents, charts, widget, rulers };
}

export function toggleAgent(prefs, agent) {
  const cur = normalizePrefs(prefs);
  if (!(agent in cur.agents)) return cur;
  return { ...cur, agents: { ...cur.agents, [agent]: !cur.agents[agent] } };
}

// Turning a chart on turns its agent on.
export function toggleChart(prefs, chartId) {
  const cur = normalizePrefs(prefs);
  const spec = CHART_SPECS.find((c) => c.id === chartId);
  if (!spec) return cur;
  const nextVal = !cur.charts[chartId];
  return {
    ...cur,
    agents: nextVal ? { ...cur.agents, [spec.agent]: true } : { ...cur.agents },
    charts: { ...cur.charts, [chartId]: nextVal },
  };
}

// The widget's window for one agent. Any choice but "off" turns the agent on.
export function setWidgetMode(prefs, agent, mode) {
  const cur = normalizePrefs(prefs);
  if (!(agent in cur.agents) || !WIDGET_MODES.includes(mode)) return cur;
  return {
    ...cur,
    agents: mode !== "off" ? { ...cur.agents, [agent]: true } : { ...cur.agents },
    widget: { ...cur.widget, [agent]: mode },
  };
}

export function setRulers(prefs, mode) {
  const cur = normalizePrefs(prefs);
  if (!RULER_MODES.includes(mode)) return cur;
  return { ...cur, rulers: mode };
}

export function resetPrefs() {
  return normalizePrefs(null);
}

export function chartEnabled(prefs, spec) {
  const p = normalizePrefs(prefs);
  return Boolean(p.agents[spec.agent] && p.charts[spec.id]);
}

// What the widget shows for each agent: its choice, or "off" while the agent is off.
export function widgetModes(prefs) {
  const p = normalizePrefs(prefs);
  const out = {};
  for (const a of AGENT_LIST) out[a] = p.agents[a] ? p.widget[a] : "off";
  return out;
}

// Whether the dialog shows the ruler of `agent`'s weekly (`week` true) or shorter window.
export function rulerEnabled(prefs, agent, week) {
  const p = normalizePrefs(prefs);
  if (!p.agents[agent] || p.rulers === "off") return false;
  if (p.rulers === "all") return true;
  return Boolean(p.charts[`${agent}:${week ? "week" : "5h"}`]);
}
