// Agent 运行：Claude / Gemini / Codex 会话的内置子代理与外部调用（codex-run、agy-run、claude-run）实时情况。
// 数据只来自 `agent-runs ls|show|stop --json`（见 docs/SPEC.md）；本 mod 不解析事件文件。
// 三种形态：右侧停靠（dock）、整页标签（page，props.expanded）、钉出的单项浮窗（pin，props.pin）。

import { View, div, svg } from "gpui-kit";
import { h_flex, v_flex, ScrollHandle, TextView, InputState, Input, Popover } from "gpui-base";
import { checking, closeOverlay, exec, focused, home, notify, openOverlay, panes, props, run, setBadge, setShared, settings, shared, terminals, theme, watchFolder, window } from "herdr";

const MOD = "agent-runs";
const PAGE_NAME = "Agent 运行";
const FAST_MS = 2500; // 有未结束的运行时
const SLOW_MS = 10000; // 全部结束时
const RECENT_DONE = 4; // 折叠前保留的已结束条数
const NOTIFY_MIN_MS = 30000; // 短于此的运行结束时不通知
const cli = () => `${home()}/.local/bin/agent-runs`;
const registry = () => `${home()}/.cache/agent-runs/_registry`;

const LIVE = new Set(["running", "reconnecting", "quiet", "stalled"]);
// 颜色之外再用符号区分，卡住与失败不只靠红色分辨。
const STATE = {
  running: { label: "运行中", tone: "working", glyph: "●" },
  reconnecting: { label: "重连中", tone: "working", glyph: "↻" },
  quiet: { label: "暂无输出", tone: "working", glyph: "○" },
  stalled: { label: "疑似卡住", tone: "blocked", glyph: "!" },
  done: { label: "已完成", tone: "done", glyph: "✓" },
  failed: { label: "失败", tone: "blocked", glyph: "✗" },
  killed: { label: "已停止", tone: "idle", glyph: "■" },
  orphaned: { label: "异常中断", tone: "blocked", glyph: "✗" },
};
const URGENCY = { stalled: 0, reconnecting: 1, running: 2, quiet: 2 };
const BUCKETS = [
  { key: "live", label: "运行中", tone: "working", has: (s) => s === "running" || s === "reconnecting" || s === "quiet" },
  { key: "stalled", label: "疑似卡住", tone: "blocked", has: (s) => s === "stalled" },
  { key: "done", label: "已完成", tone: "done", has: (s) => s === "done" },
  { key: "failed", label: "失败", tone: "blocked", has: (s) => s === "failed" || s === "orphaned" },
  { key: "killed", label: "已停止", tone: "idle", has: (s) => s === "killed" },
];
const KIND = {
  claude: { label: "Claude", color: "#d97757" },
  codex: { label: "Codex", color: null },
  agy: { label: "Gemini", color: "#7aa2f7" },
  opencode: { label: "OpenCode", color: "#9ece6a" },
};
// 连续出现的已完成只读/检索工具合并成折叠组，减少长动态刷屏；运行中与报错永不折叠。
const READ_TOOLS = new Set([
  "read", "read_file", "view_file", "view_file_outline", "view_code_item",
  "grep", "grep_search", "glob", "find_by_name", "list_dir", "ls",
  "web_search", "websearch", "webfetch", "image_view", "search", "inspect", "list",
]);
const kindOf = (k) => KIND[k] ?? { label: String(k), color: null };
const stateOf = (s) => STATE[s] ?? { label: String(s), tone: "idle", glyph: "?" };
const isSubagent = (r) => r.source === "subagent";

const pad = (n) => String(n).padStart(2, "0");
// 时长：45s、8m 12s、1h 04m。
function dur(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  if (h) return `${h}h ${pad(m)}m`;
  return m ? `${m}m ${pad(x)}s` : `${x}s`;
}
// 相对时间：刚刚、20 秒前、12 分钟前、3 小时前、2 天前。
function ago(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  if (s < 10) return "刚刚";
  if (s < 60) return `${s} 秒前`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} 分钟前`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h} 小时前` : `${Math.floor(h / 24)} 天前`;
}
// 单步耗时：0.4s、15.1s、1m 05s。
function secs(d) {
  if (d == null) return "";
  if (d < 60) return `${d < 10 ? d.toFixed(1) : Math.round(d)}s`;
  const total = Math.round(d);
  return `${Math.floor(total / 60)}m ${pad(total % 60)}s`;
}
function hms(ms) {
  const d = new Date(ms);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
const kilo = (n) => (n >= 1000000 ? `${(n / 1000000).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
const shortSid = (sid) => (sid ? String(sid).slice(0, 8) : "");
// 时刻：今天 18:16；其他日子 12/02 18:16。
function hm(ms) {
  const d = new Date(ms);
  const t = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return d.toDateString() === new Date().toDateString() ? t : `${pad(d.getMonth() + 1)}/${pad(d.getDate())} ${t}`;
}
// 会话怎样接续到下一段：/clear 换成新会话；/branch（记录里是 fork）从此处分出新会话，原会话仍可回去。
const VIA = { clear: "/clear", fork: "/branch" };
const viaCmd = (via) => VIA[via] ?? `/${via ?? "?"}`;
const base = (p) => String(p ?? "").replace(/\/+$/, "").split("/").pop();
const lines = (s) => String(s ?? "").replace(/\s+$/, "").split("\n");

// 一步的显示文字：命令带 $，文本输出与思考带前缀，空文本给明确占位。
function stepText(kind, text) {
  if (kind === "command") return `$ ${text}`;
  if (kind === "message") return String(text ?? "").trim() ? `输出 · ${text}` : "输出 · （无文本输出）";
  if (kind === "reasoning") return `思考 · ${String(text ?? "").trim() || "（推理）"}`;
  return text;
}

function isReadTool(s) {
  if (s.kind !== "tool" || s.status !== "ok") return false;
  const name = String(s.text ?? "").trim().split(/\s+/)[0].toLowerCase();
  return READ_TOOLS.has(name);
}

// 把连续 >=2 条已完成的只读/检索工具步合并成一个折叠组。
function groupTimeline(steps) {
  const out = [];
  let buf = [];
  const flush = () => {
    if (buf.length >= 2) out.push({ type: "group", key: `g-${buf[0].i}-${buf[buf.length - 1].i}`, steps: buf });
    else for (const s of buf) out.push({ type: "step", step: s });
    buf = [];
  };
  for (const s of steps) {
    if (isReadTool(s)) buf.push(s);
    else { flush(); out.push({ type: "step", step: s }); }
  }
  flush();
  return out;
}

function loadPrefs() {
  try {
    const raw = JSON.parse(localStorage.getItem(`${MOD}.prefs`) ?? "{}");
    return {
      pinned: Array.isArray(raw.pinned) ? raw.pinned : [],
      hidden: Array.isArray(raw.hidden) ? raw.hidden : [],
      names: raw.names && typeof raw.names === "object" ? raw.names : {},
    };
  } catch {
    return { pinned: [], hidden: [], names: {} };
  }
}

// 已结束的时刻；异常中断的没有结束时间，用最近活动或开始时间代替。
function endAt(r) {
  return r.ended_at ?? r.last_event_at ?? r.started_at;
}

// 选中时默认打开的页：运行中看动态，完成看结果，失败类的外部 agent 看日志。
function defaultTab(r) {
  if (!r || LIVE.has(r.state)) return "timeline";
  if (r.state === "done") return "result";
  return isSubagent(r) ? "timeline" : "log";
}

export default class AgentRuns extends View {
  init(_props, cx) {
    const p = props() ?? {};
    this.pin = p.pin ?? null;
    this.mode = this.pin ? "pin" : p.expanded ? "page" : "dock";
    // 整页标签打开时焦点在自己身上，没有可跟随的终端：默认看全部。
    const savedScope = localStorage.getItem(`${MOD}.scope`);
    this.scope = this.mode === "page" ? "all" : (savedScope === "all" ? "all" : "session");
    this.pinnedSession = null; // 固定在"本会话"里查看的会话 id
    this.history = false; // true：ls --all
    this.showHidden = false; // 显示面板侧隐藏的运行
    this.filter = null; // 汇总条上点选的状态桶
    this.term = null; // 跟随的终端地址（聚焦离开终端时保留上一个）
    this.data = null; // ls --json
    this.error = null; // "missing" 或一句错误
    this.sel = null;
    this.tab = "timeline";
    this.detail = null; // show --json
    this.detailFor = null;
    this.detailError = null;
    this.showOld = false;
    this.openSegments = new Set(); // 「本会话」里展开了已结束项的更早各段（"段 id>下一段 id"）
    this.lineages = new Map(); // 会话 id -> 见过的 lineage：24 小时列表不再列出该会话时仍可用
    this.sessionResume = new Map(); // 会话 id -> 见过的 terminal_resume_cmd
    this.resumeMenu = false; // 外部运行详情栏「复制续接命令」弹出菜单是否展开
    this.copied = null; // 刚复制的按钮 id，显示"已复制 ✓"
    this.prev = null; // id -> state，判断通知用
    this.busy = false;
    this.again = false;
    this.detailSeq = 0;
    this.stepScroll = ScrollHandle.new(); // 动态页：从旧到新，停在最新一步
    this.size = null;
    this.prefs = loadPrefs(); // 本地非破坏性管理：置顶 / 隐藏 / 别名
    this.openGroups = new Set(); // 已展开的只读工具组 key
    this.openReasoning = new Set(); // 已展开的思考块 key
    this.renaming = null; // 正在行内改名的 run id
    this.renameInput = null;
    this.confirmStop = null; // 二次确认停止的 run id
    this.stopping = null; // 正在执行 agent-runs stop 的 run id
    this.stopForce = null; // SIGTERM 超时后等待强制 KILL 的 run id
    this.stopError = null;
    if (this.pin) this.select(this.pin, null);
    if (checking()) return;

    cx.spawn(async (cx) => {
      await exec("mkdir", ["-p", `${registry()}/runs`, `${registry()}/sessions`]);
      if (this.mode !== "pin") {
        cx.spawn(async (cx) => {
          for (;;) {
            await watchFolder(registry());
            if (window()?.visible !== false) await this.refresh(cx);
          }
        });
      }
      for (;;) {
        if (window()?.visible !== false) await this.refresh(cx);
        await cx.sleep(this.anyLive() ? FAST_MS : SLOW_MS);
      }
    });
  }

  savePrefs() {
    localStorage.setItem(`${MOD}.prefs`, JSON.stringify(this.prefs));
  }

  isPinned(id) {
    return this.prefs.pinned.includes(id);
  }

  isHidden(id) {
    return this.prefs.hidden.includes(id);
  }

  titleOf(r) {
    return this.prefs.names[r.id] || r.title;
  }

  togglePin(id, cx) {
    this.prefs.pinned = this.isPinned(id)
      ? this.prefs.pinned.filter((x) => x !== id)
      : [id, ...this.prefs.pinned.slice(0, 99)];
    this.savePrefs();
    cx.notify();
  }

  toggleHide(id, cx) {
    const hiding = !this.isHidden(id);
    this.prefs.hidden = hiding
      ? [id, ...this.prefs.hidden.slice(0, 199)]
      : this.prefs.hidden.filter((x) => x !== id);
    this.savePrefs();
    if (hiding && !this.showHidden && this.sel === id && this.mode !== "pin") this.closeDetail(cx);
    else cx.notify();
  }

  unhideAll(cx) {
    this.prefs.hidden = [];
    this.showHidden = false;
    this.savePrefs();
    cx.notify();
  }

  releaseRename() {
    if (this.renameInput) this.renameInput.release();
    this.renameInput = null;
    this.renaming = null;
  }

  startRename(r, cx) {
    this.releaseRename();
    const cur = this.titleOf(r);
    this.renaming = r.id;
    this.renameInput = InputState.new({ value: cur, placeholder: r.title });
    if (cur) this.renameInput.set_selected_range({ start: 0, end: cur.length });
    this.renameInput.on("submit", (_e, cx) => this.commitRename(r, cx));
    this.renameInput.focus();
    cx.notify();
  }

  commitRename(r, cx) {
    if (!this.renameInput || this.renaming !== r.id) return;
    const next = this.renameInput.value().trim().slice(0, 60);
    if (!next || next === r.title) delete this.prefs.names[r.id];
    else this.prefs.names[r.id] = next;
    this.savePrefs();
    this.releaseRename();
    cx.notify();
  }

  anyLive() {
    if (this.mode === "pin") return !this.detail || LIVE.has(this.detail.state);
    return (this.data?.runs ?? []).some((r) => LIVE.has(r.state));
  }

  find(id) {
    return (this.data?.runs ?? []).find((r) => r.id === id) ?? null;
  }

  select(id, listed) {
    if (this.sel === id) return;
    this.releaseRename();
    this.sel = id;
    this.tab = defaultTab(listed);
    this.detail = null;
    this.detailFor = null;
    this.detailError = null;
    this.openGroups.clear();
    this.openReasoning.clear();
    this.confirmStop = null;
    this.stopForce = null;
    this.stopError = null;
    this.resumeMenu = false;
  }

  refreshNow(cx) {
    cx.spawn(async (cx) => this.refresh(cx));
  }

  async refresh(cx) {
    // 进行中又有请求（切换历史、目录变化）：本次结束后再读一遍。
    if (this.busy) { this.again = true; return; }
    this.busy = true;
    cx.notify();
    do {
      this.again = false;
      try {
        await this.load();
      } catch (e) {
        // exec 只在程序起不来时拒绝：多半是还没装。
        this.error = /ENOENT|not found|No such file|cannot start|failed to spawn/i.test(String(e?.message ?? e)) ? "missing" : String(e?.message ?? e);
      }
    } while (this.again);
    this.busy = false;
    cx.notify();
  }

  async load() {
    if (this.mode !== "pin") {
      const r = await exec(cli(), this.history ? ["ls", "--json", "--all"] : ["ls", "--json"], { timeout: 15000 });
      if (r.code !== 0) this.error = r.stderr.trim() || `agent-runs 退出码 ${r.code}`;
      else {
        this.data = JSON.parse(r.stdout);
        for (const s of this.data.sessions ?? []) {
          if (s.lineage?.length) this.lineages.set(s.session_id, s.lineage);
          if (s.terminal_resume_cmd) this.sessionResume.set(s.session_id, s.terminal_resume_cmd);
          for (const l of s.lineage ?? []) {
            if (l.terminal_resume_cmd) this.sessionResume.set(l.session_id, l.terminal_resume_cmd);
          }
        }
        this.error = null;
        this.announce();
      }
    }
    if (this.sel) await this.loadDetail(this.sel);
  }

  atBottom() {
    const h = this.stepScroll;
    return h.offset().y + h.viewport_size().height >= h.content_size().height - 1;
  }

  // 动态页最后一个子元素就是最新一步/组（截断提示在最上面）。
  toLatestStep() {
    const r = this.detail;
    if (this.tab !== "timeline" || !r?.timeline?.length) return;
    const entries = groupTimeline(r.timeline);
    const more = r.steps != null && r.steps > r.timeline.length;
    this.stepScroll.scroll_to_item(entries.length - 1 + (more ? 1 : 0));
  }

  async loadDetail(id) {
    const have = this.detailFor === id && this.detail;
    // 已结束且列表里状态、原因、模型与强度都没变：详情不会再变（模型与强度可能稍后才从
    // opencode 的会话库查到）。不在列表里的（钉住的窗口、范围外）照常重读，因为运行目录可能被后续运行复用。
    const listed = this.find(id);
    if (have && !LIVE.has(this.detail.state) && listed && listed.state === this.detail.state
      && listed.state_reason === this.detail.state_reason
      && listed.model === this.detail.model && listed.effort === this.detail.effort
      && listed.resume_cmd === this.detail.resume_cmd
      && listed.terminal_resume_cmd === this.detail.terminal_resume_cmd) return;
    const seq = ++this.detailSeq; // 只接受最新一次请求的结果
    let r;
    try {
      r = await exec(cli(), ["show", id, "--json", "--events", "200"], { timeout: 15000 });
    } catch (e) {
      r = { code: -1, stderr: String(e?.message ?? e) };
    }
    if (this.sel !== id || seq !== this.detailSeq) return;
    const first = this.detailFor !== id;
    this.detailFor = id;
    if (r.code === 0) {
      // 已在底部（或刚打开这一项）时跟到最新一步；往上翻看时不打扰。
      const follow = first || this.atBottom();
      this.detail = JSON.parse(r.stdout);
      this.detailError = null;
      if (first) this.tab = defaultTab(this.detail);
      if (follow) this.toLatestStep();
    } else {
      this.detail = null;
      this.resumeMenu = false; // 操作栏随详情卸下：恢复后不自己弹出
      this.detailError = r.code === 3 ? "这条记录已不存在（可能已被清理）" : r.stderr.trim() || `agent-runs show 退出码 ${r.code}`;
    }
  }

  requestStop(id, cx) {
    this.confirmStop = id;
    this.stopError = null;
    cx.notify();
    cx.spawn(async (cx) => {
      await cx.sleep(4000);
      if (this.confirmStop === id) { this.confirmStop = null; cx.notify(); }
    });
  }

  stopRun(id, force, cx) {
    this.confirmStop = null;
    this.stopForce = null;
    this.stopError = null;
    this.stopping = id;
    cx.notify();
    cx.spawn(async (cx) => {
      const args = force ? ["stop", id, "--force", "--timeout", "0", "--json"] : ["stop", id, "--json"];
      try {
        const res = await exec(cli(), args, { timeout: 15000 });
        if (this.stopping === id) this.stopping = null;
        let payload = null;
        try { payload = JSON.parse(res.stdout); } catch {}
        if (res.code === 1 && !force) {
          this.stopForce = id;
          this.stopError = payload?.message ?? "已发送 SIGTERM，进程仍在退出中，可点“强制终止”";
        } else if (res.code !== 0) {
          this.stopError = payload?.message || res.stderr.trim() || `停止失败（退出码 ${res.code}）`;
        }
      } catch (e) {
        if (this.stopping === id) this.stopping = null;
        this.stopError = String(e?.message ?? e);
      }
      await this.refresh(cx);
      cx.notify();
    });
  }

  // 运行结束或进入疑似卡住时发通知；同一事件在多个副本间只发一次。
  // 不通知：前台内置子代理（主控本来就在等它）、主动停止的、30 秒内就结束的。
  // Dock 角标为当前疑似卡住的数量。
  announce() {
    const runs = this.data.runs;
    if (this.prev) {
      for (const r of runs) {
        const before = this.prev.get(r.id);
        if (before === undefined || before === r.state) continue;
        const ended = LIVE.has(before) && !LIVE.has(r.state);
        if (!ended && r.state !== "stalled") continue;
        if (isSubagent(r) && !r.background) continue;
        if (r.state === "killed") continue;
        if (ended && endAt(r) - r.started_at < NOTIFY_MIN_MS) continue;
        // 卡住按"进入卡住时的最近活动时间"区分：恢复后再次卡住会再提醒。
        const key = `${r.id}:${r.state}:${r.state === "stalled" ? r.last_event_at : ""}`;
        const sent = shared(`${MOD}.notified`) ?? [];
        if (sent.includes(key)) continue;
        setShared(`${MOD}.notified`, [...sent.slice(-50), key]);
        const title = this.titleOf(r);
        notify({
          // 标题如"Codex已完成"；正文一行（通知只显示正文第一行）：运行标题 · 原因。
          title: `${kindOf(r.kind).label}${stateOf(r.state).label}`,
          body: [title, r.state_reason].filter(Boolean).join(" · ") || undefined,
          level: r.state === "done" ? "success" : r.state === "stalled" ? "warning" : "error",
          // mod 命令收不到参数，所以点击时用新标签钉住这一项。
          action: { name: "tab.new", args: { name: title || kindOf(r.kind).label, mod: MOD, props: { pin: r.id, tab: true } } },
        });
      }
    }
    this.prev = new Map(runs.map((r) => [r.id, r.state]));
    const stalled = runs.filter((r) => r.state === "stalled").length;
    setBadge(stalled ? String(stalled) : null);
  }

  liveTerminals() {
    return new Set((panes() ?? []).map((p) => p.terminal).filter(Boolean));
  }

  // Herdr 里还活着的终端，含「Send back」停放、没有窗格的（liveTerminals 只含有窗格、能跳转的）。
  aliveTerminals() {
    return new Set((terminals() ?? []).map((x) => x.address).filter(Boolean));
  }

  sessionMap() {
    return new Map((this.data?.sessions ?? []).map((s) => [s.session_id, s]));
  }

  // Herdr 显示这个终端的前台是 shell、也没有 Agent 报告状态：里面没有在跑的 Agent。登记仍说会话存活时
  // （如 Codex 会话由共享的 app-server 承载，TUI 退出后那个进程还在）也不再当它活跃。找不到窗格时不作判断。
  // 用 shell 脚本包装启动的主控前台也是 shell，但 Claude Code、Codex、agy 运行时都向 Herdr 报告状态，不会落入此判断。
  idleShell(term) {
    const p = term ? (panes() ?? []).find((x) => x.terminal === term) : null;
    return Boolean(p?.program?.shell && !p.status && !p.app);
  }

  // 会话活跃：列表这么说，且 Herdr 没有确认它所在的终端已是空闲的 shell（没有终端或取不到窗格时以列表为准）。
  activeHere(s) {
    return Boolean(s?.active && !this.idleShell(s.hc_terminal));
  }

  activeSessionOn(term) {
    if (!term) return null;
    let best = null;
    for (const s of this.data?.sessions ?? []) {
      if (s.hc_terminal !== term || !this.activeHere(s)) continue;
      if (!best || (s.updated_at ?? s.started_at) > (best.updated_at ?? best.started_at)) best = s;
    }
    return best;
  }

  // 会话经 /clear、/branch 而来的更早各段，由近到远：{ sid, via, until, next, terminal_resume_cmd }。
  // until 是下一段开始的时刻，只有此前启动的运行算这段的；next 是接续它的会话。
  chainOf(sid) {
    const out = [];
    let next = sid;
    for (const l of this.sessionMap().get(sid)?.lineage ?? this.lineages.get(sid) ?? []) {
      out.push({ sid: l.session_id, via: l.via, until: l.until, next, terminal_resume_cmd: l.terminal_resume_cmd ?? null });
      next = l.session_id;
    }
    return out;
  }

  // 在终端里续接会话 sid 的命令（known：调用方已有的）。会话还在它的终端里运行时不给：另开一份会和它冲突。
  // 终端已关而登记仍活跃的（如 Codex 共享守护进程里的会话）照给：那里已没有可回去的终端。
  sessionResumeCmd(sid, session = null, known = null) {
    const s = session ?? (sid ? this.sessionMap().get(sid) : null);
    if (this.activeHere(s) && (!s.hc_terminal || this.aliveTerminals().has(s.hc_terminal))) return null;
    return known ?? s?.terminal_resume_cmd ?? (sid ? this.sessionResume.get(sid) : null) ?? null;
  }

  // 固定查看或跟随会话 sid 时列出哪些运行：它自己的，以及更早各段里在接续之前启动的。
  inView(sid, chain = this.chainOf(sid)) {
    return (r) => r.session === sid || chain.some((g) => g.sid === r.session && r.started_at < g.until);
  }

  // 这个终端里更早的另一段对话（退出后重开 claude 不接续旧会话）：不在 skip 里、固定查看时有可见运行、
  // 最近活动（登记更新与它会列出的运行——含已隐藏的——最后时刻取较晚）的那个会话；并列时取接续者。没有则为 null。
  earlierOn(term, skip) {
    if (!term) return null;
    const all = this.data?.runs ?? [];
    let best = null;
    for (const s of this.data?.sessions ?? []) {
      if (s.hc_terminal !== term || skip.has(s.session_id)) continue;
      const sid = s.session_id;
      const chain = this.chainOf(sid);
      const mine = all.filter(this.inView(sid, chain));
      const runs = mine.filter((r) => this.showHidden || !this.isHidden(r.id));
      if (!runs.length) continue;
      // 结束时刻可能只精确到秒而最后事件到毫秒：每个运行取开始、结束、最后事件中最晚的。
      const seen = Math.max(s.updated_at ?? s.started_at ?? 0, ...mine.map((r) => Math.max(r.started_at ?? 0, r.ended_at ?? 0, r.last_event_at ?? 0)));
      if (!best || seen > best.seen || (seen === best.seen && chain.some((g) => g.sid === best.sid))) best = { sid, session: s, seen, runs };
    }
    return best;
  }

  earlierHint(t, e) {
    const live = e.runs.filter((r) => LIVE.has(r.state)).length;
    const tip = [e.session.project, `最后活动 ${hm(e.seen)}`].filter(Boolean).join(" · ")
      + "。退出后新开的会话不接续它；固定查看后，点标题旁的 ✕ 回到跟随当前终端";
    const resumeCmd = this.sessionResumeCmd(e.sid, e.session);
    return v_flex().id("ar-earlier").mt(14).items_center().gap(6)
      .child(div().text_size(12).text_color(t.muted).whitespace_normal().text_center()
        .child(`此终端之前的会话 ${shortSid(e.sid)} 有 ${e.runs.length} 个运行${live ? `（${live} 个仍在运行）` : ""}`))
      .child(h_flex().gap(6).flex_wrap().justify_center()
        .child(this.button(t, "ar-earlier-go", "查看该会话", (_e, cx) => { this.pinnedSession = e.sid; this.filter = null; cx.notify(); }, true, tip))
        .when(Boolean(resumeCmd), (el) => el.child(this.button(t, "ar-earlier-resume", "复制续接命令",
          (_e, cx) => this.copy(cx, "ar-earlier-resume", resumeCmd), true, `复制命令以在终端继续该会话：\n${resumeCmd}`))));
  }

  boundSession() {
    if (this.pinnedSession) {
      return { sid: this.pinnedSession, session: this.sessionMap().get(this.pinnedSession) ?? null, pinned: true };
    }
    const active = this.activeSessionOn(this.term);
    return { sid: active?.session_id ?? null, session: active, pinned: false };
  }

  jumpState(sid, session, terminal, runs = []) {
    if (!terminal) return { ok: false, tip: "没有关联的终端" };
    if (!this.liveTerminals().has(terminal)) return { ok: false, tip: "终端已关闭，无法跳转" };
    // 登记里的主控会话已退出、终端回到 shell：没有可去的 Agent。不在登记里的（在 shell 里直接跑的包装脚本
    // 及其子代理，前台就是 shell；独立详情窗不载入会话列表）不受此限。
    if (session && this.idleShell(terminal)) return { ok: false, tip: "该终端里已没有运行中的 Agent，无法跳转" };
    if (this.mode === "pin") return { ok: true, tip: `跳转到终端 ${terminal}` };
    if (this.activeHere(session) && session.hc_terminal === terminal) return { ok: true, tip: `跳转到活跃会话所在终端 (${terminal})` };
    // 同一条会话链：这个会话已 /clear 或 /branch 成该终端现在的会话（它自己的登记可能已不在）。
    const now = sid ? this.activeSessionOn(terminal) : null;
    if (now?.lineage?.some((l) => l.session_id === sid)) {
      return { ok: true, tip: `跳转到终端 ${terminal}（已接续为会话 ${shortSid(now.session_id)}）` };
    }
    if (session) {
      if (session.alive) return { ok: false, tip: "该终端已切换到其他会话，无法跳转" };
      return { ok: false, tip: "该会话已结束，无法跳转" };
    }
    if (sid) return { ok: false, tip: "该会话当前未活跃，无法跳转" };
    if (runs.some((r) => LIVE.has(r.state))) return { ok: true, tip: `跳转到终端 ${terminal}` };
    return { ok: false, tip: "运行已结束，无法跳转" };
  }

  // 没有终端记录的会话（如登记已清掉的更早会话）：由它经 /clear、/branch 而来的活跃会话所在的终端。
  successorTerminal(sid) {
    if (!sid) return null;
    for (const s of this.data?.sessions ?? []) {
      if (s.hc_terminal && this.activeHere(s) && s.lineage?.some((l) => l.session_id === sid)) return s.hc_terminal;
    }
    return null;
  }

  jumpTo(terminal) {
    if (terminal && this.liveTerminals().has(terminal)) run("pane.focus", { terminal });
  }

  rawScoped() {
    const runs = this.data?.runs ?? [];
    if (this.scope === "all") return runs;
    const bound = this.boundSession();
    if (bound.sid) return runs.filter(this.inView(bound.sid));
    return this.term ? runs.filter((r) => !r.session && r.terminal === this.term) : [];
  }

  scoped() {
    const runs = this.rawScoped();
    return this.showHidden ? runs : runs.filter((r) => !this.isHidden(r.id));
  }

  // ---- 绘制 ----

  render(cx) {
    const t = theme();
    const f = focused();
    if (f?.terminal && this.mode !== "pin") {
      if (this.term && f.terminal !== this.term) this.pinnedSession = null;
      this.term = f.terminal;
    }
    const root = v_flex().id("ar-root").size_full().min_h(0).bg(t.chrome).text_size(13).text_color(t.foreground)
      .on_size_change((size, cx) => { this.size = size; cx.notify(); });
    if (this.mode === "pin") return root.child(this.detailView(t));
    if (this.mode === "page") {
      return root.child(h_flex().flex_1().min_h(0).items_start()
        .child(v_flex().w(340).h_full().flex_none().min_h(0).border_r(1).border_color(t.border).child(this.header(t)).child(this.body(t)))
        .child(v_flex().flex_1().h_full().min_w(0).min_h(0).child(this.sel ? this.detailView(t) : this.hint(t, "选中左侧一项查看详情"))));
    }
    const h = this.size?.height ?? 640;
    return root
      .child(this.header(t))
      .child(v_flex().flex_1().min_h(0).child(this.body(t)))
      .when(Boolean(this.sel), (el) => el.child(v_flex().h(Math.round(h * 0.56)).flex_none().min_h(0).border_t(1).border_color(t.border).child(this.detailView(t))));
  }

  iconBtn(t, id, label, tip, fn, color = null) {
    return div().id(id).px(5).rounded(4).text_color(color ?? t.muted).cursor_pointer()
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).tooltip(tip).on_click(fn).child(label);
  }

  header(t) {
    const seg = (key, label, tip) => div().id(`ar-scope-${key}`).px(8).py(1).rounded(4).text_size(12).cursor_pointer()
      .text_color(this.scope === key ? t.foreground : t.muted)
      .when(this.scope === key, (el) => el.bg(t.raised))
      .hover((s) => s.text_color(t.foreground))
      .tooltip(tip)
      .on_click((_e, cx) => {
        this.scope = key;
        this.pinnedSession = null;
        localStorage.setItem(`${MOD}.scope`, key);
        cx.notify();
      })
      .child(label);
    const bound = this.scope === "session" ? this.boundSession() : null;
    const badgeText = bound ? (bound.sid ? shortSid(bound.sid) : this.term) : null;
    const earlier = bound?.sid ? this.chainOf(bound.sid).length : 0;
    const badgeTip = bound?.session
      ? [kindOf(bound.session.host).label, bound.session.project, bound.session.hc_terminal, `会话 ${shortSid(bound.sid)}`,
        earlier ? `含 /clear、/branch 前的 ${earlier} 段` : null].filter(Boolean).join(" · ")
      : (bound?.sid ? `会话 ${shortSid(bound.sid)}` : this.term ? `终端 ${this.term}` : null);
    const runs = this.scoped();
    const buckets = BUCKETS.map((b) => [b, runs.filter((r) => b.has(r.state)).length]).filter(([b, n]) => n > 0 || this.filter === b.key);
    return v_flex().flex_none().border_b(1).border_color(t.border)
      .child(h_flex().px(12).pt(10).pb(6).gap(8).items_center()
        .child(h_flex().flex_1().min_w(0).gap(6).items_center()
          .child(svg("mods/agent-runs/icon.svg").size(15).flex_none().text_color(t.muted))
          .child(div().flex_none().font_semibold().child("Agent 运行"))
          .when(this.scope === "session" && Boolean(badgeText), (el) => el.child(div().min_w(0).truncate().text_size(11.5).text_color(t.dim)
            .when(Boolean(badgeTip), (d) => d.tooltip(badgeTip)).child(badgeText)))
          .when(this.scope === "session" && Boolean(bound?.pinned), (el) => el.child(
            this.iconBtn(t, "ar-unpin-sess", "✕", "取消固定，跟随当前终端", (_e, cx) => { this.pinnedSession = null; cx.notify(); }))))
        .child(h_flex().flex_none().p(2).rounded(6).bg(t.surface)
          .child(seg("session", "本会话", "只看当前活跃会话（或选定会话）派出的 Agent"))
          .child(seg("all", "全部", "所有终端与会话")))
        .child(this.iconBtn(t, "ar-refresh", this.busy ? "…" : "↻", "立即刷新", (_e, cx) => this.refreshNow(cx)))
        // 整页本身就是标签，用标签的 ✕ 关闭；这里只在停靠面板里给"展开"。
        .when(this.mode !== "page", (el) => el.child(
          this.iconBtn(t, "ar-expand", "⤢", "展开为整页标签", () => run("tab.new", { name: PAGE_NAME, mod: MOD, props: { expanded: true } })))))
      .when(buckets.length > 0, (el) => el.child(h_flex().px(8).pb(6).gap(2).flex_wrap().text_size(12)
        .children(buckets.map(([b, n]) => h_flex().id(`ar-b-${b.key}`).px(4).py(1).gap(3).rounded(4).cursor_pointer()
          .text_color(this.filter === b.key ? t.foreground : t.muted)
          .when(this.filter === b.key, (el) => el.bg(t.raised))
          .hover((s) => s.bg(t.hover))
          .tooltip(this.filter === b.key ? "取消筛选" : `只看${b.label}`)
          .on_click((_e, cx) => { this.filter = this.filter === b.key ? null : b.key; cx.notify(); })
          .child(div().font_semibold().text_color(t[b.tone]).child(String(n)))
          .child(b.label)))))
      // 某个来源（Codex / Gemini 的子代理库）读不了：其余照常列出，这里说明缺了什么。
      .when(Boolean(this.data?.warnings?.length), (el) => el.child(div().px(12).pb(6).text_size(11.5).text_color(t.blocked)
        .whitespace_normal().child(this.data.warnings.join("\n"))));
  }

  hint(t, text, sub, action) {
    return v_flex().flex_1().items_center().pt(28).px(16).gap(6)
      .child(div().text_color(t.foreground).child(text))
      .when(Boolean(sub), (el) => el.child(div().text_size(12).text_color(t.muted).whitespace_normal().text_center().child(sub)))
      .when(Boolean(action), (el) => el.child(this.button(t, `ar-hint-${action?.[0]}`, action[0], action[1])));
  }

  button(t, id, label, fn, enabled = true, tip = null, tone = null) {
    return div().id(id).flex_none().px(8).py(2).rounded(5).border(1)
      .border_color(tone ? t[tone] : t.border)
      .text_size(12)
      .text_color(enabled ? (tone ? t[tone] : t.foreground) : t.dim)
      .when(Boolean(tip), (el) => el.tooltip(tip))
      .when(enabled, (el) => el.cursor_pointer().hover((s) => s.bg(t.hover)).on_click(fn))
      .child(this.copied === id ? "已复制 ✓" : label);
  }

  copy(cx, id, text) {
    cx.write_to_clipboard(text);
    this.copied = id;
    cx.notify();
    cx.spawn(async (cx) => {
      await cx.sleep(1500);
      if (this.copied === id) this.copied = null;
      cx.notify();
    });
  }

  toAll(cx) {
    this.scope = "all";
    this.pinnedSession = null;
    localStorage.setItem(`${MOD}.scope`, "all");
    cx.notify();
  }

  body(t) {
    if (this.error === "missing") return this.hint(t, "找不到 agent-runs 命令", "在 herdr-agents 仓库的 agent-runs-monitor 目录里运行 ./install.sh，它会把命令装到 ~/.local/bin。");
    if (this.error && !this.data) return this.hint(t, "读取失败", this.error.slice(0, 300), ["重试", (_e, cx) => this.refreshNow(cx)]);
    if (!this.data) return this.hint(t, "读取中…");
    const all = this.data.runs;
    const rawRuns = this.rawScoped();
    const hiddenCount = rawRuns.filter((r) => this.isHidden(r.id)).length;
    const runs = this.scoped();
    if (runs.length === 0) {
      if (hiddenCount > 0 && !this.showHidden) {
        const bound = this.scope === "session" ? this.boundSession() : null;
        const hint = this.hint(t, `当前范围的 ${hiddenCount} 项记录已隐藏`, "隐藏仅影响本面板视图，不删除底层日志。", ["显示已隐藏项", (_e, cx) => { this.showHidden = true; cx.notify(); }]);
        if (bound?.sid) {
          const synth = { key: bound.sid, session: bound.session, sid: bound.sid, terminal: bound.session?.hc_terminal ?? null, runs: [], pinned: false };
          return v_flex().id("ar-list").flex_1().min_h(0).pb(8).overflow_y_scrollbar()
            .child(this.groupHeader(t, synth))
            .child(hint);
        }
        return hint;
      }
      if (this.scope === "all") {
        return this.history
          ? this.hint(t, "没有任何 Agent 运行记录")
          : this.hint(t, "最近 24 小时没有 Agent 运行", null, ["显示全部历史", (_e, cx) => { this.history = true; this.refreshNow(cx); }]);
      }
      const others = all.filter((r) => LIVE.has(r.state) && !this.isHidden(r.id)).length;
      const go = [others ? `查看全部（${others} 项运行中）` : "查看全部", (_e, cx) => this.toAll(cx)];
      const bound = this.boundSession();
      // 跟随终端时，给这个终端里更早的另一段对话一个入口（固定查看某会话时不给）。
      const earlier = bound.pinned ? null
        : this.earlierOn(this.term, new Set(bound.sid ? [bound.sid, ...this.chainOf(bound.sid).map((g) => g.sid)] : []));
      const withEarlier = (el) => el.when(Boolean(earlier), (x) => x.child(this.earlierHint(t, earlier)));
      if (bound.sid) {
        const synth = { key: bound.sid, session: bound.session, sid: bound.sid, terminal: bound.session?.hc_terminal ?? null, runs: [], pinned: false };
        const action = bound.pinned ? ["跟随当前终端", (_e, cx) => { this.pinnedSession = null; cx.notify(); }] : go;
        return v_flex().id("ar-list").flex_1().min_h(0).pb(8).overflow_y_scrollbar()
          .child(this.groupHeader(t, synth))
          .child(withEarlier(this.hint(t, "当前会话暂无 Agent 运行记录", "该会话派出的子代理或外部 Agent 会实时出现在这里。", action)));
      }
      return this.term
        ? v_flex().id("ar-list").flex_1().min_h(0).pb(8).overflow_y_scrollbar()
          .child(withEarlier(this.hint(t, "当前终端没有活跃的 Agent 会话", "在终端里启动 Claude、Gemini（agy）或 Codex 会话后，这里会自动绑定到该会话。", go)))
        : this.hint(t, "还没有聚焦的终端", "点一下运行 Agent 的终端，这里就会绑定并显示该会话派出的 Agent。", go);
    }
    const bucket = BUCKETS.find((b) => b.key === this.filter);
    const filtered = bucket ? runs.filter((r) => bucket.has(r.state)) : runs;
    // 「本会话」：当前会话照旧；它经 /clear、/branch 而来的更早各段另列在后面。
    const bound = this.scope === "session" ? this.boundSession() : null;
    const chain = bound?.sid ? this.chainOf(bound.sid) : [];
    const segSids = new Set(chain.map((g) => g.sid));
    const picked = filtered.filter((r) => !segSids.has(r.session));
    const older = filtered.filter((r) => segSids.has(r.session));
    const pinRank = (r) => (this.isPinned(r.id) ? 0 : 1);
    const live = picked.filter((r) => LIVE.has(r.state))
      .sort((a, b) => pinRank(a) - pinRank(b) || URGENCY[a.state] - URGENCY[b.state] || a.started_at - b.started_at);
    const ended = picked.filter((r) => !LIVE.has(r.state))
      .sort((a, b) => pinRank(a) - pinRank(b) || endAt(b) - endAt(a));
    // 置顶的已结束项永不折叠进"更早结束"。
    const pinnedEnded = ended.filter((r) => this.isPinned(r.id));
    const regularEnded = ended.filter((r) => !this.isPinned(r.id));
    const keepRegular = this.showOld || bucket ? regularEnded : regularEnded.slice(0, RECENT_DONE);
    const keep = [...pinnedEnded, ...keepRegular];
    const hiddenOld = regularEnded.length - keepRegular.length;
    const sessions = this.sessionMap();
    const groups = [];
    for (const r of [...live, ...keep]) {
      const key = r.session ?? `t:${r.terminal ?? ""}`;
      let g = groups.find((x) => x.key === key);
      if (!g) groups.push((g = { key, session: sessions.get(r.session) ?? null, sid: r.session, terminal: r.terminal, runs: [], pinned: false }));
      if (this.isPinned(r.id)) g.pinned = true;
      g.runs.push(r);
    }
    const activeSid = this.activeSessionOn(this.term)?.session_id ?? null;
    // 整体视图里，当前终端活跃会话排最前，其次含置顶项的组，再其次其他活跃会话；其余按组内最紧急的一项。
    groups.sort((a, b) => {
      if (this.scope === "all" && activeSid) {
        const activeDiff = (b.sid === activeSid) - (a.sid === activeSid);
        if (activeDiff) return activeDiff;
      }
      const pinDiff = (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0);
      if (pinDiff) return pinDiff;
      if (this.scope === "all") return (this.activeHere(b.session) ? 1 : 0) - (this.activeHere(a.session) ? 1 : 0);
      return 0;
    });
    const rows = [];
    if (bound?.sid && !groups.some((g) => g.sid === bound.sid)) {
      // 当前会话自己还没有可见运行（如仅更早各段有运行，或按状态筛选后为空）：仍给出当前会话头，免得旧运行看着像它的或丢失会话操作。
      rows.push(this.groupHeader(t, { key: bound.sid, session: bound.session, sid: bound.sid, terminal: bound.session?.hc_terminal ?? null, runs: [], pinned: false }));
      if (chain.length && !bucket) rows.push(div().px(12).pl(28).py(4).text_size(12).text_color(t.dim).child(`${viaCmd(chain[0].via)} 后暂无新运行`));
    }
    for (const g of groups) {
      rows.push(this.groupHeader(t, g));
      g.runs.forEach((r, i) => {
        if (i > 0 && LIVE.has(g.runs[i - 1].state) && !LIVE.has(r.state)) rows.push(div().mx(12).my(3).h(1).bg(t.border));
        rows.push(this.row(t, r));
      });
    }
    const segRows = [];
    for (const seg of chain) {
      const mine = older.filter((r) => r.session === seg.sid);
      if (!mine.length) continue;
      // 收起时仍列出：还在跑的、到 /clear 或 /branch 时还在跑而之后才结束的（成败都要看到）、置顶的。
      // 结束时刻不明的（异常中断）也列出：最后输出的时刻不说明它何时停的。
      const sticky = (r) => LIVE.has(r.state) || r.ended_at == null || r.ended_at > seg.until || this.isPinned(r.id);
      const open = this.openSegments.has(`${seg.sid}>${seg.next}`) || Boolean(bucket);
      const folded = mine.filter((r) => !sticky(r));
      const shown = (open ? mine : mine.filter(sticky)).sort((a, b) =>
        (LIVE.has(b.state) - LIVE.has(a.state)) || (LIVE.has(a.state) ? URGENCY[a.state] - URGENCY[b.state] || a.started_at - b.started_at : endAt(b) - endAt(a)));
      segRows.push(this.segmentHeader(t, seg, folded, open, !bucket));
      for (const r of shown) segRows.push(this.row(t, r));
    }

    if (hiddenOld > 0 || (this.showOld && !bucket && regularEnded.length > RECENT_DONE)) {
      rows.push(div().id("ar-more").px(12).py(6).text_size(12).text_color(t.dim).cursor_pointer().hover((s) => s.text_color(t.foreground))
        .on_click((_e, cx) => { this.showOld = !this.showOld; cx.notify(); })
        .child(this.showOld ? "收起更早结束的 ▾" : `更早结束的 ${hiddenOld} 项 ▸`));
    }
    if (segRows.length) rows.push(div().mx(12).mt(8).h(1).bg(t.border), ...segRows);
    rows.push(h_flex().px(12).pt(6).gap(6).flex_wrap().text_size(11.5).text_color(t.dim)
      .child(this.history ? "显示全部历史" : "显示运行中及最近 24 小时")
      .child(div().id("ar-hist").cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.accent))
        .on_click((_e, cx) => { this.history = !this.history; this.refreshNow(cx); })
        .child(this.history ? "只看最近 24 小时" : "显示全部历史"))
      .when(hiddenCount > 0, (el) => el.child("·")
        .child(div().id("ar-hidden-toggle").cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.accent))
          .on_click((_e, cx) => { this.showHidden = !this.showHidden; cx.notify(); })
          .child(this.showHidden ? "收起已隐藏" : `已隐藏 ${hiddenCount} 项`))
        .when(this.showHidden, (el2) => el2.child(div().id("ar-unhide-all").cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.accent))
          .on_click((_e, cx) => this.unhideAll(cx)).child("全部恢复")))));
    if (this.error) rows.push(div().px(12).py(6).text_size(11.5).text_color(t.blocked).whitespace_normal().child(`刷新失败，列表停在上次结果：${this.error.slice(0, 160)}`));
    return v_flex().id("ar-list").flex_1().min_h(0).pb(8).overflow_y_scrollbar().children(rows);
  }

  sessionResumeLink(t, id, cmd) {
    return div().id(id).flex_none().cursor_pointer()
      .text_color(this.copied === id ? t.done : t.dim)
      .hover((s) => s.text_color(t.accent))
      .tooltip(`复制命令以在终端继续该会话：\n${cmd}`)
      .on_click((_e, cx) => { cx.stop_propagation(); this.copy(cx, id, cmd); })
      .child(this.copied === id ? "已复制 ✓" : "复制续接命令");
  }

  // 「本会话」里一段更早的会话：怎样接续到下一段、何时；已结束的项可展开。
  segmentHeader(t, seg, folded, open, toggle) {
    const at = hm(seg.until);
    const tip = seg.via === "fork"
      ? `${at} 从会话 ${shortSid(seg.sid)} /branch 出会话 ${shortSid(seg.next)}；只列分支前启动的运行，之后的在「全部」里`
      : `会话 ${shortSid(seg.sid)} 在 ${at} ${viaCmd(seg.via)} 后接续为会话 ${shortSid(seg.next)}；只列此前启动的运行`;
    const failed = folded.filter((r) => r.state === "failed" || r.state === "orphaned").length;
    const resumeCmd = this.sessionResumeCmd(seg.sid, null, seg.terminal_resume_cmd);
    return h_flex().id(`ar-seg-${seg.sid}`).px(12).pt(8).pb(3).gap(6).items_center().text_size(11.5).text_color(t.dim)
      .child(div().id(`ar-seg-l-${seg.sid}`).flex_1().min_w(0).truncate().text_color(t.muted).tooltip(tip)
        .child(`${viaCmd(seg.via)} 前 · ${at} · ${shortSid(seg.sid)}`))
      .when(Boolean(resumeCmd), (el) => el.child(this.sessionResumeLink(t, `ar-seg-resume-${seg.sid}`, resumeCmd)))
      .when(toggle && folded.length > 0, (el) => el.child(div().id(`ar-seg-t-${seg.sid}`).flex_none().px(4).rounded(4).cursor_pointer()
        .hover((s) => s.bg(t.hover).text_color(t.foreground))
        .on_click((_e, cx) => {
          const key = `${seg.sid}>${seg.next}`;
          if (this.openSegments.has(key)) this.openSegments.delete(key);
          else this.openSegments.add(key);
          cx.notify();
        })
        .child(open ? "收起 ▾" : `已结束 ${folded.length} 项${failed ? `（${failed} 项失败）` : ""} ▸`)));
  }

  groupHeader(t, g) {
    const from = this.scope === "all" ? g.session?.lineage?.[0] : null;
    const head = this.groupLine(t, g);
    return from
      ? v_flex().id(`ar-gw-${g.key}`).child(head)
        .child(div().px(12).pl(20).pb(2).text_size(11).text_color(t.dim).child(`↳ ${viaCmd(from.via)} 自 ${shortSid(from.session_id)}`))
      : head;
  }

  groupLine(t, g) {
    const first = g.runs[0] ?? null;
    const name = g.session?.project || (first?.workdir ? base(first.workdir) : null) || (g.sid ? `会话 ${shortSid(g.sid)}` : "未关联会话");
    const host = g.session?.host ? kindOf(g.session.host).label : null;
    const bits = [host, g.terminal, g.sid && name !== `会话 ${shortSid(g.sid)}` ? `会话 ${shortSid(g.sid)}` : null].filter(Boolean).join(" · ");
    const term = g.terminal ?? this.successorTerminal(g.sid);
    const jump = this.jumpState(g.sid, g.session, term, g.runs);
    const resumeCmd = this.sessionResumeCmd(g.sid, g.session);
    const canPick = this.scope === "all" && Boolean(g.sid);
    return h_flex().id(`ar-g-${g.key}`).px(12).pt(8).pb(3).gap(6).items_center().text_size(11.5).text_color(t.dim)
      .child(h_flex().id(`ar-gsel-${g.key}`).flex_1().min_w(0).overflow_hidden().gap(4)
        .when(canPick, (el) => el.cursor_pointer().hover((s) => s.text_color(t.foreground)).tooltip("只看该会话")
          .on_click((_e, cx) => {
            this.pinnedSession = g.sid;
            this.scope = "session";
            localStorage.setItem(`${MOD}.scope`, "session");
            cx.notify();
          }))
        .child(div().flex_none().max_w(180).truncate().text_color(t.muted).child(name))
        .when(Boolean(bits), (el) => el.child(div().min_w(0).truncate().child(`· ${bits}`))))
      .when(Boolean(resumeCmd), (el) => el.child(this.sessionResumeLink(t, `ar-sresume-${g.key}`, resumeCmd)))
      .when(Boolean(term), (el) => el.child(jump.ok
        ? div().id(`ar-jump-${g.key}`).flex_none().cursor_pointer().hover((s) => s.text_color(t.accent))
            .tooltip(jump.tip).on_click(() => this.jumpTo(term)).child("跳转终端 ↗")
        : div().id(`ar-jump-${g.key}`).flex_none().text_color(t.dim).opacity(0.45)
            .tooltip(jump.tip).child("跳转终端 ↗")));
  }

  glyph(t, state) {
    const s = stateOf(state);
    return div().w(12).flex_none().text_center().text_size(11).font_semibold().text_color(t[s.tone] ?? t.idle)
      .when(state === "running", (el) => el.loop("opacity", { from: 0.35, to: 1, period: 1400 }))
      .child(s.glyph);
  }

  badge(t, kind) {
    const k = kindOf(kind);
    return div().flex_none().px(5).rounded(3).border(1).border_color(t.border).text_size(10.5).text_color(k.color ?? t.foreground).child(k.label);
  }

  // 内置子代理的类型/角色（Explore、research、Rawls 等）作小标签；general-purpose 不标。
  subtypeTag(t, r) {
    return isSubagent(r) && r.subtype && r.subtype !== "general-purpose"
      ? div().flex_none().text_size(10.5).text_color(t.dim).child(r.subtype)
      : null;
  }

  // 第二行：运行中给当前一步，卡住/重连/结束给原因。
  status(t, r) {
    const s = stateOf(r.state);
    if (r.state === "stalled" || r.state === "reconnecting") return { text: [s.label, r.state_reason].filter(Boolean).join(" · "), color: t[s.tone], fresh: false };
    if (LIVE.has(r.state)) return { text: r.current ? stepText(r.current.kind, r.current.text) : "启动中…", color: r.current?.kind === "error" ? t.blocked : t.dim, mono: r.current?.kind === "command", fresh: true };
    const tail = r.state === "done" ? (r.steps ? `${r.steps} 步` : null) : r.state_reason;
    return { text: [s.label, tail].filter(Boolean).join(" · "), color: r.state === "done" || r.state === "killed" ? t.dim : t[s.tone], fresh: true };
  }

  row(t, r) {
    const now = this.data?.now ?? Date.now();
    const sel = this.sel === r.id;
    const pinned = this.isPinned(r.id);
    const hidden = this.isHidden(r.id);
    const st = this.status(t, r);
    const fresh = !st.fresh ? "" : LIVE.has(r.state) ? (r.last_event_at ? ago(now - r.last_event_at) : "") : ago(now - endAt(r));
    const tag = this.subtypeTag(t, r);
    return v_flex().id(`ar-r-${r.id}`).px(12).py(5).gap(1).cursor_pointer().border_l(2)
      .border_color(sel ? t.accent : r.state === "stalled" ? t.blocked : pinned ? t.working : t.chrome)
      .when(sel, (el) => el.bg(t.selected ?? t.raised))
      .when(hidden, (el) => el.opacity(0.6))
      .hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => {
        this.select(r.id, r);
        cx.notify();
        cx.spawn(async (cx) => { await this.loadDetail(r.id); cx.notify(); });
      })
      .child(h_flex().gap(6).items_center()
        .child(this.glyph(t, r.state))
        .child(this.badge(t, r.kind))
        .when(pinned, (el) => el.child(div().flex_none().text_size(10.5).text_color(t.accent).child("★")))
        .child(div().flex_1().min_w(0).truncate().child(this.titleOf(r)))
        .when(hidden, (el) => el.child(div().flex_none().text_size(10).text_color(t.dim).child("已隐藏")))
        .when(Boolean(tag), (el) => el.child(tag))
        .child(div().flex_none().text_size(12).text_color(t.muted).child(dur((LIVE.has(r.state) ? now : endAt(r)) - r.started_at))))
      .child(h_flex().pl(18).gap(6).text_size(12)
        .child(div().flex_1().min_w(0).truncate().text_color(st.color).when(Boolean(st.mono), (el) => el.font_family(this.mono())).child(st.text))
        .when(Boolean(fresh), (el) => el.child(div().flex_none().text_color(r.state === "quiet" ? t.working : t.dim).child(fresh))));
  }

  mono() {
    return settings()?.font_family ?? "Menlo";
  }

  closeDetail(cx) {
    this.releaseRename();
    if (this.mode === "pin") closeOverlay(props()?.overlay);
    else {
      this.sel = null;
      this.detail = null;
      this.detailFor = null;
      this.confirmStop = null;
      this.stopForce = null;
      this.stopError = null;
      this.resumeMenu = false;
      cx.notify();
    }
  }

  // 详情头部遥测条：耗时/步数、输入与缓存命中率、输出与估算速度（TPS）、推理 token。
  telemetryStrip(t, r, now, live) {
    const pill = (label, val, sub, subTone = null) => h_flex().px(7).py(2).gap(4).rounded(5).bg(t.surface).border(1).border_color(t.border).items_center().text_size(11)
      .child(div().text_color(t.dim).child(label))
      .child(div().font_semibold().text_color(t.foreground).child(val))
      .when(Boolean(sub), (el) => el.child(div().text_color(subTone ? t[subTone] : t.muted).child(sub)));
    const elapsed = dur((live ? now : endAt(r)) - r.started_at);
    const items = [pill(live ? "已运行" : "耗时", elapsed, r.steps != null ? `${r.steps} 步` : null)];
    if (r.tokens) {
      const inp = r.tokens.input ?? 0;
      const out = r.tokens.output ?? 0;
      const cached = r.tokens.cached ?? 0;
      const reasoning = r.tokens.reasoning ?? 0;
      const totalIn = r.kind === "codex" ? inp : inp + cached;
      const hit = r.telemetry?.cache_hit_pct;
      const tps = r.telemetry?.output_tps;
      items.push(pill("输入", kilo(totalIn), hit != null ? `缓存 ${Math.round(hit)}%` : null, hit >= 50 ? "done" : null));
      items.push(pill("输出", kilo(out), tps != null ? `${tps} tok/s` : null));
      if (reasoning > 0) items.push(pill("推理", kilo(reasoning), null));
    }
    return h_flex().pt(2).gap(5).flex_wrap().children(items);
  }

  detailView(t) {
    const r = this.detailFor === this.sel ? this.detail : null;
    if (!r) {
      const close = this.iconBtn(t, "ar-dclose", "✕", "关闭详情", (_e, cx) => { cx.stop_propagation(); this.closeDetail(cx); });
      const top = h_flex().flex_none().px(12).pt(8).child(div().flex_1()).child(close);
      return v_flex().flex_1().min_h(0).child(top)
        .child(this.detailError ? this.hint(t, "读不到这一项", this.detailError.slice(0, 200)) : this.hint(t, "读取中…"));
    }
    const now = this.data?.now ?? Date.now();
    const live = LIVE.has(r.state);
    const s = stateOf(r.state);
    const pinned = this.isPinned(r.id);
    const hidden = this.isHidden(r.id);
    const statusLine = [
      s.label,
      r.state_reason,
      live ? (r.last_event_at ? `最近活动 ${ago(now - r.last_event_at)}` : null) : `${ago(now - endAt(r))}结束`,
    ].filter(Boolean).join(" · ");
    // "default"：该模型自己的默认推理强度（如 opencode 未指定 variant）
    const effort = r.effort === "default" ? "默认强度" : r.effort;
    const specLine = [
      r.model,
      isSubagent(r)
        ? [r.background ? "后台子代理" : "前台子代理", effort].filter(Boolean).join(" · ")
        : [r.mode, effort, r.sandbox].filter(Boolean).join(" · ") || null,
    ].filter(Boolean).join(" · ");
    const tabs = [["timeline", "动态", null], ["brief", "简报", null], ["result", "结果", null], ...(isSubagent(r) ? [] : [["log", "日志", "stderr"]])];
    if (!tabs.some(([k]) => k === this.tab)) this.tab = "timeline";
    const tag = this.subtypeTag(t, r);
    const titleRow = this.renaming === r.id && this.renameInput
      ? h_flex().gap(6).items_center().on_key_down((e, cx) => { if (e.key === "escape") { this.releaseRename(); cx.notify(); cx.stop_propagation(); } })
        .child(Input.new(this.renameInput).flex_1().min_w(0).h(26).px(8).rounded(6).border_1().border_color(t.accent).bg(t.background).text_size(12.5).text_color(t.foreground))
        .child(this.button(t, "ar-rn-ok", "保存", (_e, cx) => this.commitRename(r, cx)))
        .child(this.button(t, "ar-rn-no", "取消", (_e, cx) => { this.releaseRename(); cx.notify(); }))
      : h_flex().gap(5).items_center()
        .child(this.glyph(t, r.state))
        .child(this.badge(t, r.kind))
        .child(div().flex_1().min_w(0).truncate().font_semibold().child(this.titleOf(r)))
        .when(Boolean(tag), (el) => el.child(tag))
        .child(this.iconBtn(t, "ar-star", pinned ? "★" : "☆", pinned ? "取消置顶" : "置顶到列表顶部", (_e, cx) => this.togglePin(r.id, cx), pinned ? t.accent : null))
        .child(this.iconBtn(t, "ar-rename", "✎", "重命名（仅本面板显示）", (_e, cx) => this.startRename(r, cx)))
        .child(this.iconBtn(t, "ar-hide", hidden ? "◉" : "⊘", hidden ? "恢复在列表显示" : "从列表隐藏（不删日志）", (_e, cx) => this.toggleHide(r.id, cx)))
        .when(this.mode !== "pin", (el) => el.child(this.iconBtn(t, "ar-pin", "⧉", "钉成浮窗（只显示这一项）", () =>
          openOverlay({ mod: MOD, kind: "window", key: `${MOD}-${r.id}`, width: 560, height: 600, props: { pin: r.id } }))))
        // 钉在标签页里（点通知打开的）时由标签自己的 ✕ 关闭。
        .when(!props()?.tab, (el) => el.child(this.iconBtn(t, "ar-dclose", "✕", this.mode === "pin" ? "关闭浮窗" : "关闭详情", (_e, cx) => { cx.stop_propagation(); this.closeDetail(cx); })));
    return v_flex().flex_1().min_h(0)
      .child(v_flex().flex_none().px(12).pt(8).pb(6).gap(3)
        .child(titleRow)
        .child(div().text_size(12).text_color(live && r.state !== "stalled" ? t.muted : t[s.tone]).whitespace_normal().child(statusLine))
        .when(Boolean(specLine), (el) => el.child(div().text_size(11.5).text_color(t.dim).whitespace_normal().child(specLine)))
        .child(this.telemetryStrip(t, r, now, live)))
      .child(h_flex().flex_none().px(8).gap(2).border_b(1).border_color(t.border)
        .children(tabs.map(([k, label, tip]) => div().id(`ar-tab-${k}`).px(8).py(4).text_size(12).cursor_pointer().border_b(2)
          .border_color(this.tab === k ? t.accent : t.chrome)
          .text_color(this.tab === k ? t.foreground : t.muted)
          .hover((s) => s.text_color(t.foreground))
          .when(Boolean(tip), (el) => el.tooltip(tip))
          .on_click((_e, cx) => { this.tab = k; this.toLatestStep(); cx.notify(); })
          .child(label))))
      .child(this.tabBody(t, r))
      .when(Boolean(this.stopError), (el) => el.child(div().px(12).py(4).text_size(11.5).text_color(t.blocked).whitespace_normal().child(this.stopError)))
      .child(this.actions(t, r));
  }

  tabBody(t, r) {
    const area = v_flex().id(`ar-body-${this.tab}`).flex_1().min_h(0).overflow_y_scrollbar();
    const live = LIVE.has(r.state);
    if (this.tab === "timeline") {
      const steps = r.timeline ?? []; // 从旧到新
      if (steps.length === 0) return area.child(this.hint(t, live ? "还没有步骤" : "没有记录到步骤"));
      const entries = groupTimeline(steps);
      const more = r.steps != null && r.steps > steps.length;
      return area.py(4).track_scroll(this.stepScroll)
        .when(more, (el) => el.child(div().px(12).py(6).text_size(11.5).text_color(t.dim).child(`只显示最近 ${steps.length} 步（共 ${r.steps} 步），更早的见运行目录里的事件文件`)))
        .children(entries.map((entry) => entry.type === "group" ? this.toolGroupCard(t, entry) : this.stepItem(t, entry.step)));
    }
    if (this.tab === "brief") {
      return r.prompt_preview
        ? area.px(14).py(8).child(TextView.markdown(`ar-brief-${r.id}`, r.prompt_preview).raw_html(false).selectable(true))
        : area.child(this.hint(t, "没有简报"));
    }
    if (this.tab === "result") {
      return r.final_preview
        ? area.px(14).py(8).child(TextView.markdown(`ar-final-${r.id}`, r.final_preview).raw_html(false).selectable(true))
        : area.child(this.hint(t, live ? "运行结束后在这里显示结果" : "没有最终答复"));
    }
    const text = r.stderr_tail ?? "";
    return text.trim()
      ? area.px(12).py(8).text_size(11.5).text_color(t.muted).font_family(this.mono()).children(lines(text).map((l, i) => div().id(`ar-e-${i}`).whitespace_normal().child(l || " ")))
      : area.child(this.hint(t, "日志为空"));
  }

  toolGroupCard(t, g) {
    const open = this.openGroups.has(g.key);
    const counts = new Map();
    let totalDur = 0, hasDur = false;
    for (const s of g.steps) {
      const name = String(s.text ?? "").trim().split(/\s+/)[0] || "tool";
      counts.set(name, (counts.get(name) ?? 0) + 1);
      if (s.duration_s != null) { totalDur += s.duration_s; hasDur = true; }
    }
    const summary = [...counts.entries()].slice(0, 3).map(([k, n]) => n > 1 ? `${k} ×${n}` : k).join(" · ");
    const firstAt = g.steps.find((s) => s.at)?.at ?? null;
    const right = [firstAt ? hms(firstAt) : null, hasDur ? secs(totalDur) : null].filter(Boolean).join(" · ");
    return v_flex().id(`ar-${g.key}`).mx(10).my(2).rounded(6).border(1).border_color(t.border).bg(t.surface)
      .child(h_flex().px(8).py(4).gap(6).items_center().text_size(11.5).cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { if (open) this.openGroups.delete(g.key); else this.openGroups.add(g.key); cx.notify(); })
        .child(div().w(10).flex_none().text_color(t.dim).child(open ? "▾" : "▸"))
        .child(div().flex_none().text_color(t.done).child("✓"))
        .child(div().flex_none().text_color(t.muted).child(`${g.steps.length} 项查看/检索`))
        .child(div().flex_1().min_w(0).truncate().text_color(t.dim).child(summary))
        .when(Boolean(right), (el) => el.child(div().flex_none().text_color(t.dim).child(right))))
      .when(open, (el) => el.child(v_flex().pb(3).border_t(1).border_color(t.border).children(g.steps.map((s) => this.stepRow(t, s, true)))));
  }

  reasoningCard(t, s) {
    const key = `r-${s.i}`;
    const open = this.openReasoning.has(key);
    const body = String(s.text ?? "").trim() || "（推理）";
    const preview = body.replace(/\s+/g, " ");
    const right = [s.at ? hms(s.at) : null, s.status === "running" ? "进行中" : secs(s.duration_s)].filter(Boolean).join(" · ");
    return v_flex().id(`ar-s-${s.i}`).mx(10).my(2).rounded(6).border_l(2).border_color(t.border).bg(t.surface)
      .child(h_flex().px(8).py(4).gap(6).items_center().text_size(11.5).cursor_pointer().hover((s) => s.bg(t.hover))
        .on_click((_e, cx) => { if (open) this.openReasoning.delete(key); else this.openReasoning.add(key); cx.notify(); })
        .child(div().w(10).flex_none().text_color(t.dim).child(open ? "▾" : "▸"))
        .child(div().flex_none().text_color(t.muted).child("思考"))
        .when(!open, (el) => el.child(div().flex_1().min_w(0).truncate().text_color(t.dim).child(preview)))
        .when(open, (el) => el.child(div().flex_1()))
        .when(Boolean(right), (el) => el.child(div().flex_none().text_color(t.dim).child(right))))
      .when(open, (el) => el.child(div().px(10).pb(6).text_size(11.5).text_color(t.muted).whitespace_normal().child(body)));
  }

  stepItem(t, s) {
    if (s.kind === "reasoning") return this.reasoningCard(t, s);
    return this.stepRow(t, s, false);
  }

  stepRow(t, s, nested = false) {
    const icon = s.status === "running" ? "◐" : s.status === "error" ? "✗" : s.kind === "other" ? "·" : "✓";
    const tone = s.status === "running" ? t.working : s.status === "error" ? t.blocked : s.kind === "other" ? t.dim : t.done;
    const right = [s.at ? hms(s.at) : null, s.status === "running" ? "进行中" : secs(s.duration_s)].filter(Boolean).join(" · ");
    const emptyMsg = s.kind === "message" && !String(s.text ?? "").trim();
    const text = lines(stepText(s.kind, s.text)).slice(0, 6).join("\n");
    return h_flex().id(`ar-s-${s.i}`).px(nested ? 10 : 12).py(2).gap(8).items_start().text_size(12)
      .child(div().w(12).flex_none().text_color(tone).child(icon))
      .child(v_flex().flex_1().min_w(0)
        .child(div().whitespace_normal().text_color(s.kind === "other" || emptyMsg ? t.dim : s.status === "error" ? t.blocked : t.foreground)
          .when(s.kind === "command", (el) => el.font_family(this.mono()).text_size(11.5)).child(text))
        .when(Boolean(s.detail), (el) => el.child(div().text_color(t.dim).whitespace_normal().child(s.detail))))
      .when(Boolean(right), (el) => el.child(div().flex_none().text_color(t.dim).child(right)));
  }

  resumeAction(t, r, live) {
    const termCmd = r.terminal_resume_cmd || null;
    const wrapCmd = r.resume_cmd || null;
    const liveWarn = "运行中续接会与当前运行冲突，等它结束再用";
    if (termCmd && wrapCmd) {
      const copied = this.copied === "ar-resume";
      const trigger = div().id("ar-resume").flex_none().px(8).py(2).rounded(5).border(1)
        .border_color(t.border).text_size(12)
        .text_color(copied ? t.done : t.foreground)
        .cursor_pointer().hover((s) => s.bg(t.hover))
        .tooltip(live ? `${liveWarn}；点击选择终端交互或脚本续接` : "选择复制终端交互续接或包装脚本续接命令")
        .child(copied ? "已复制 ✓" : "复制续接命令 ▾");
      const item = (id, title, cmd) => v_flex().id(id).w_full().min_w(0).overflow_hidden().px(8).py(5).gap(2).rounded(4).cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .tooltip(cmd)
        .on_click((_e, cx) => {
          cx.stop_propagation();
          this.resumeMenu = false;
          this.copy(cx, "ar-resume", cmd);
        })
        .child(div().text_size(12).text_color(t.foreground).child(title))
        .child(div().w_full().min_w(0).truncate().text_size(11).text_color(t.dim).font_family(this.mono()).child(cmd));
      const menu = v_flex().id("ar-resume-menu").min_w(240).max_w(340).p(4).gap(2).rounded(6)
        .border(1).border_color(t.border).bg(t.popover ?? t.raised ?? t.surface).shadow_md()
        .when(live, (el) => el.child(div().px(8).pt(3).pb(4).border_b(1).border_color(t.border)
          .text_size(11).text_color(t.working).whitespace_normal().child(liveWarn)))
        .child(item("ar-resume-term", "在终端中继续（交互）", termCmd))
        .child(item("ar-resume-wrap", "包装脚本续接（非交互）", wrapCmd));
      return Popover.new("ar-resume-pop").anchor("bottom_left")
        .open(this.resumeMenu)
        .on_open_change((open, cx) => { this.resumeMenu = open; cx.notify(); })
        .trigger(trigger)
        .content(menu);
    }
    const onlyCmd = termCmd || wrapCmd;
    const tip = onlyCmd
      ? (live ? `${liveWarn}\n${onlyCmd}` : `复制命令：\n${onlyCmd}`)
      : (live ? "还没有可续接的会话 id" : "没有可续接的会话 id");
    return this.button(t, "ar-resume", "复制续接命令", (_e, cx) => this.copy(cx, "ar-resume", onlyCmd), Boolean(onlyCmd), tip);
  }

  // 底部操作栏：运行中外部 run 提供二次确认停止；第一个常规按钮随当前页变化。
  actions(t, r) {
    const live = LIVE.has(r.state);
    const canStop = live && !isSubagent(r);
    const file = { brief: [r.paths?.prompt, "打开简报文件"], result: [r.paths?.final, "打开结果文件"], log: [r.paths?.stderr, "打开日志文件"] }[this.tab];
    const fileOk = Boolean(file?.[0]) && (this.tab !== "result" || Boolean(r.final_preview)) && (this.tab !== "brief" || Boolean(r.prompt_preview));
    const stopBtns = [];
    if (canStop) {
      if (this.stopping === r.id) {
        stopBtns.push(this.button(t, "ar-stopping", "正在停止…", null, false));
      } else if (this.stopForce === r.id) {
        stopBtns.push(this.button(t, "ar-stop-kill", "强制终止 (KILL)", (_e, cx) => this.stopRun(r.id, true, cx), true, "发送 SIGKILL 强制结束进程树", "blocked"));
        stopBtns.push(this.button(t, "ar-stop-cancel", "取消", (_e, cx) => { this.stopForce = null; this.stopError = null; cx.notify(); }));
      } else if (this.confirmStop === r.id) {
        stopBtns.push(this.button(t, "ar-stop-ok", "确认停止？", (_e, cx) => this.stopRun(r.id, false, cx), true, "发送 SIGTERM 终止该外部运行", "blocked"));
        stopBtns.push(this.button(t, "ar-stop-no", "取消", (_e, cx) => { this.confirmStop = null; cx.notify(); }));
      } else {
        stopBtns.push(this.button(t, "ar-stop", "停止", (_e, cx) => this.requestStop(r.id, cx), true, "停止当前运行中的外部 Agent", "blocked"));
      }
    }
    const term = r.terminal ?? this.successorTerminal(r.session);
    const jump = this.jumpState(r.session, this.sessionMap().get(r.session) ?? null, term, [r]);
    return h_flex().flex_none().px(12).py(8).gap(6).flex_wrap().border_t(1).border_color(t.border)
      .children(stopBtns)
      .when(fileOk, (el) => el.child(this.button(t, "ar-file", file[1], () => { exec("open", [file[0]]); })))
      .child(this.button(t, "ar-open", "打开运行目录", () => { exec("open", [r.run_dir]); }))
      .child(this.button(t, "ar-copy", "复制目录路径", (_e, cx) => this.copy(cx, "ar-copy", r.run_dir)))
      .when(!isSubagent(r), (el) => el.child(this.resumeAction(t, r, live)))
      .when(Boolean(term), (el) => el.child(this.button(t, "ar-goto", "跳转终端 ↗", () => this.jumpTo(term), jump.ok, jump.tip)));
  }
}
