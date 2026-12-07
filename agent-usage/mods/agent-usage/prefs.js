// User display preferences for agent-usage (persisted via Herdr shared state `agent-usage.prefs`).
// Pure JS so it runs under both gpui-shell and node tests.

export const PREFS_KEY = "agent-usage.prefs";

export const AGENT_LIST = ["claude", "codex", "gemini", "agy3p"];

export const AGENT_LABELS = {
  claude: "Claude",
  codex: "Codex (GPT)",
  gemini: "Gemini",
  agy3p: "AGY 3P",
};

export const CHART_SPECS = [
  { id: "codex:week",  agent: "codex",  kind: "week", label: "Codex week",  pill: "GPT / Codex Week" },
  { id: "codex:5h",    agent: "codex",  kind: "5h",   label: "Codex 5h",    pill: "Codex 5h" },
  { id: "gemini:5h",   agent: "gemini", kind: "5h",   label: "Gemini 5h",   pill: "Gemini 5h" },
  { id: "gemini:week", agent: "gemini", kind: "week", label: "Gemini week", pill: "Gemini Week" },
  { id: "claude:5h",   agent: "claude", kind: "5h",   label: "Claude 5h",   pill: "Claude 5h" },
  { id: "claude:week", agent: "claude", kind: "week", label: "Claude week", pill: "Claude Week" },
  { id: "agy3p:5h",    agent: "agy3p",  kind: "5h",   label: "AGY 3P 5h",   pill: "AGY 3P 5h" },
  { id: "agy3p:week",  agent: "agy3p",  kind: "week", label: "AGY 3P week", pill: "AGY 3P Week" },
];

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
};

export function normalizePrefs(raw) {
  const srcAgents = raw && typeof raw.agents === "object" && raw.agents ? raw.agents : {};
  const srcCharts = raw && typeof raw.charts === "object" && raw.charts ? raw.charts : {};
  const agents = {};
  for (const a of AGENT_LIST) {
    agents[a] = typeof srcAgents[a] === "boolean" ? srcAgents[a] : DEFAULT_PREFS.agents[a];
  }
  const charts = {};
  for (const c of CHART_SPECS) {
    charts[c.id] = typeof srcCharts[c.id] === "boolean" ? srcCharts[c.id] : DEFAULT_PREFS.charts[c.id];
  }
  return { agents, charts };
}

export function toggleAgent(prefs, agent) {
  const cur = normalizePrefs(prefs);
  if (!(agent in cur.agents)) return cur;
  return {
    agents: { ...cur.agents, [agent]: !cur.agents[agent] },
    charts: { ...cur.charts },
  };
}

export function toggleChart(prefs, chartId) {
  const cur = normalizePrefs(prefs);
  const spec = CHART_SPECS.find((c) => c.id === chartId);
  if (!spec) return cur;
  const nextVal = !cur.charts[chartId];
  return {
    agents: nextVal ? { ...cur.agents, [spec.agent]: true } : { ...cur.agents },
    charts: { ...cur.charts, [chartId]: nextVal },
  };
}

export function resetPrefs() {
  return normalizePrefs(null);
}

export function chartEnabled(prefs, spec) {
  const p = normalizePrefs(prefs);
  return Boolean(p.agents[spec.agent] && p.charts[spec.id]);
}
