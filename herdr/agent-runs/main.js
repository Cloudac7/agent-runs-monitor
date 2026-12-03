// Agent 运行：Claude / Gemini / Codex 会话的内置子代理与外部调用（codex-run、agy-run、claude-run）实时情况。
// 数据只来自 `agent-runs ls|show --json`（见 docs/SPEC.md）；本 mod 不解析事件文件。
// 三种形态：右侧停靠（dock）、整页标签（page，props.expanded）、钉出的单项浮窗（pin，props.pin）。

import { View, div, svg } from "gpui-kit";
import { h_flex, v_flex, ScrollHandle, TextView } from "gpui-base";
import { checking, closeOverlay, exec, focused, home, notify, openOverlay, props, run, setBadge, setShared, settings, shared, theme, watchFolder, window } from "herdr";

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
};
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
const kilo = (n) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
const shortSid = (sid) => (sid ? String(sid).slice(0, 8) : "");
const base = (p) => String(p ?? "").replace(/\/+$/, "").split("/").pop();
const lines = (s) => String(s ?? "").replace(/\s+$/, "").split("\n");

// 一步的显示文字：命令带 $，文本输出与思考带前缀。
function stepText(kind, text) {
  if (kind === "command") return `$ ${text}`;
  if (kind === "message") return `输出 · ${text}`;
  if (kind === "reasoning") return `思考 · ${text}`;
  return text;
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
    this.scope = this.mode === "page" ? "all" : localStorage.getItem(`${MOD}.scope`) ?? "terminal";
    this.history = false; // true：ls --all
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
    this.copied = null; // 刚复制的按钮 id，显示"已复制 ✓"
    this.prev = null; // id -> state，判断通知用
    this.busy = false;
    this.again = false;
    this.detailSeq = 0;
    this.stepScroll = ScrollHandle.new(); // 动态页：从旧到新，停在最新一步
    this.size = null;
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

  anyLive() {
    if (this.mode === "pin") return !this.detail || LIVE.has(this.detail.state);
    return (this.data?.runs ?? []).some((r) => LIVE.has(r.state));
  }

  find(id) {
    return (this.data?.runs ?? []).find((r) => r.id === id) ?? null;
  }

  select(id, listed) {
    if (this.sel === id) return;
    this.sel = id;
    this.tab = defaultTab(listed);
    this.detail = null;
    this.detailFor = null;
    this.detailError = null;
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

  // 动态页最后一个子元素就是最新一步（截断提示在最上面）。
  toLatestStep() {
    const r = this.detail;
    if (this.tab !== "timeline" || !r?.timeline?.length) return;
    const more = r.steps != null && r.steps > r.timeline.length;
    this.stepScroll.scroll_to_item(r.timeline.length - 1 + (more ? 1 : 0));
  }

  async loadDetail(id) {
    const have = this.detailFor === id && this.detail;
    // 已结束且列表里状态、原因都没变：详情不会再变。不在列表里的（钉住的窗口、范围外）照常重读，
    // 因为运行目录可能被后续运行复用。
    const listed = this.find(id);
    if (have && !LIVE.has(this.detail.state) && listed && listed.state === this.detail.state
      && listed.state_reason === this.detail.state_reason) return;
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
      this.detailError = r.code === 3 ? "这条记录已不存在（可能已被清理）" : r.stderr.trim() || `agent-runs show 退出码 ${r.code}`;
    }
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
        notify({
          // 标题如"Codex已完成"；正文一行（通知只显示正文第一行）：运行标题 · 原因。
          title: `${kindOf(r.kind).label}${stateOf(r.state).label}`,
          body: [r.title, r.state_reason].filter(Boolean).join(" · ") || undefined,
          level: r.state === "done" ? "success" : r.state === "stalled" ? "warning" : "error",
          // mod 命令收不到参数，所以点击时用新标签钉住这一项。
          action: { name: "tab.new", args: { name: r.title || kindOf(r.kind).label, mod: MOD, props: { pin: r.id, tab: true } } },
        });
      }
    }
    this.prev = new Map(runs.map((r) => [r.id, r.state]));
    const stalled = runs.filter((r) => r.state === "stalled").length;
    setBadge(stalled ? String(stalled) : null);
  }

  scoped() {
    const runs = this.data?.runs ?? [];
    return this.scope === "all" ? runs : runs.filter((r) => this.term && r.terminal === this.term);
  }

  // ---- 绘制 ----

  render(cx) {
    const t = theme();
    const f = focused();
    if (f?.terminal && this.mode !== "pin") this.term = f.terminal;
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

  iconBtn(t, id, label, tip, fn) {
    return div().id(id).px(5).rounded(4).text_color(t.muted).cursor_pointer()
      .hover((s) => s.bg(t.hover).text_color(t.foreground)).tooltip(tip).on_click(fn).child(label);
  }

  header(t) {
    const seg = (key, label, tip) => div().id(`ar-scope-${key}`).px(8).py(1).rounded(4).text_size(12).cursor_pointer()
      .text_color(this.scope === key ? t.foreground : t.muted)
      .when(this.scope === key, (el) => el.bg(t.raised))
      .hover((s) => s.text_color(t.foreground))
      .tooltip(tip)
      .on_click((_e, cx) => { this.scope = key; localStorage.setItem(`${MOD}.scope`, key); cx.notify(); })
      .child(label);
    const runs = this.scoped();
    const buckets = BUCKETS.map((b) => [b, runs.filter((r) => b.has(r.state)).length]).filter(([b, n]) => n > 0 || this.filter === b.key);
    return v_flex().flex_none().border_b(1).border_color(t.border)
      .child(h_flex().px(12).pt(10).pb(6).gap(8).items_center()
        .child(h_flex().flex_1().min_w(0).gap(6).items_center()
          .child(svg("mods/agent-runs/icon.svg").size(15).flex_none().text_color(t.muted))
          .child(div().flex_none().font_semibold().child("Agent 运行"))
          .when(this.scope === "terminal" && Boolean(this.term), (el) => el.child(div().min_w(0).truncate().text_size(11.5).text_color(t.dim).child(this.term))))
        .child(h_flex().flex_none().p(2).rounded(6).bg(t.surface)
          .child(seg("terminal", "本终端", "只看聚焦终端里的会话派出的 Agent"))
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
          .child(b.label)))));
  }

  hint(t, text, sub, action) {
    return v_flex().flex_1().items_center().pt(28).px(16).gap(6)
      .child(div().text_color(t.foreground).child(text))
      .when(Boolean(sub), (el) => el.child(div().text_size(12).text_color(t.muted).whitespace_normal().text_center().child(sub)))
      .when(Boolean(action), (el) => el.child(this.button(t, `ar-hint-${action?.[0]}`, action[0], action[1])));
  }

  button(t, id, label, fn, enabled = true, tip = null) {
    return div().id(id).flex_none().px(8).py(2).rounded(5).border(1).border_color(t.border).text_size(12)
      .text_color(enabled ? t.foreground : t.dim)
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
    localStorage.setItem(`${MOD}.scope`, "all");
    cx.notify();
  }

  body(t) {
    if (this.error === "missing") return this.hint(t, "找不到 agent-runs 命令", "在 agent-runs-monitor 仓库里运行 ./install.sh，它会把命令装到 ~/.local/bin。");
    if (this.error && !this.data) return this.hint(t, "读取失败", this.error.slice(0, 300), ["重试", (_e, cx) => this.refreshNow(cx)]);
    if (!this.data) return this.hint(t, "读取中…");
    const all = this.data.runs;
    const runs = this.scoped();
    if (runs.length === 0) {
      if (this.scope === "all") {
        return this.history
          ? this.hint(t, "没有任何 Agent 运行记录")
          : this.hint(t, "最近 24 小时没有 Agent 运行", null, ["显示全部历史", (_e, cx) => { this.history = true; this.refreshNow(cx); }]);
      }
      const others = all.filter((r) => LIVE.has(r.state)).length;
      const go = [others ? `查看全部（${others} 项运行中）` : "查看全部", (_e, cx) => this.toAll(cx)];
      return this.term
        ? this.hint(t, "这个终端暂无 Agent 运行记录", "Claude、Gemini（agy）、Codex 的子代理或外部调用（codex-run / agy-run / claude-run）运行后会出现在这里。", go)
        : this.hint(t, "还没有聚焦的终端", "点一下运行 Agent 的终端，这里就会显示它派出的子代理或外部 Agent。", go);
    }
    const bucket = BUCKETS.find((b) => b.key === this.filter);
    const picked = bucket ? runs.filter((r) => bucket.has(r.state)) : runs;
    const live = picked.filter((r) => LIVE.has(r.state)).sort((a, b) => URGENCY[a.state] - URGENCY[b.state] || a.started_at - b.started_at);
    const ended = picked.filter((r) => !LIVE.has(r.state)).sort((a, b) => endAt(b) - endAt(a));
    const keep = this.showOld || bucket ? ended : ended.slice(0, RECENT_DONE);
    const hidden = ended.length - keep.length;
    const sessions = new Map((this.data.sessions ?? []).map((s) => [s.session_id, s]));
    const groups = [];
    for (const r of [...live, ...keep]) {
      const key = r.session ?? `t:${r.terminal ?? ""}`;
      let g = groups.find((x) => x.key === key);
      if (!g) groups.push((g = { key, session: sessions.get(r.session) ?? null, sid: r.session, terminal: r.terminal, runs: [] }));
      g.runs.push(r);
    }
    // 整体视图里，聚焦终端所在的组排最前；其余按组内最紧急的一项（live 已排在前面）。
    if (this.scope === "all" && this.term) groups.sort((a, b) => (b.terminal === this.term) - (a.terminal === this.term));
    const rows = [];
    for (const g of groups) {
      rows.push(this.groupHeader(t, g));
      g.runs.forEach((r, i) => {
        if (i > 0 && LIVE.has(g.runs[i - 1].state) && !LIVE.has(r.state)) rows.push(div().mx(12).my(3).h(1).bg(t.border));
        rows.push(this.row(t, r));
      });
    }
    if (hidden > 0 || (this.showOld && !bucket && ended.length > RECENT_DONE)) {
      rows.push(div().id("ar-more").px(12).py(6).text_size(12).text_color(t.dim).cursor_pointer().hover((s) => s.text_color(t.foreground))
        .on_click((_e, cx) => { this.showOld = !this.showOld; cx.notify(); })
        .child(this.showOld ? "收起更早结束的 ▾" : `更早结束的 ${hidden} 项 ▸`));
    }
    rows.push(h_flex().px(12).pt(6).gap(6).text_size(11.5).text_color(t.dim)
      .child(this.history ? "显示全部历史" : "显示运行中及最近 24 小时")
      .child(div().id("ar-hist").cursor_pointer().text_color(t.muted).hover((s) => s.text_color(t.accent))
        .on_click((_e, cx) => { this.history = !this.history; this.refreshNow(cx); })
        .child(this.history ? "只看最近 24 小时" : "显示全部历史")));
    if (this.error) rows.push(div().px(12).py(6).text_size(11.5).text_color(t.blocked).whitespace_normal().child(`刷新失败，列表停在上次结果：${this.error.slice(0, 160)}`));
    return v_flex().id("ar-list").flex_1().min_h(0).pb(8).overflow_y_scrollbar().children(rows);
  }

  groupHeader(t, g) {
    const first = g.runs[0];
    const name = g.session?.project ?? (first.workdir ? base(first.workdir) : null) ?? (g.sid ? `会话 ${shortSid(g.sid)}` : "未关联会话");
    const host = g.session?.host ? kindOf(g.session.host).label : null;
    const bits = [host, g.terminal, g.sid && name !== `会话 ${shortSid(g.sid)}` ? `会话 ${shortSid(g.sid)}` : null].filter(Boolean).join(" · ");
    return h_flex().id(`ar-g-${g.key}`).px(12).pt(8).pb(3).gap(6).items_center().text_size(11.5).text_color(t.dim)
      .child(h_flex().flex_1().min_w(0).gap(4)
        .child(div().flex_none().max_w(180).truncate().text_color(t.muted).child(name))
        .when(Boolean(bits), (el) => el.child(div().min_w(0).truncate().child(`· ${bits}`))))
      .when(Boolean(g.terminal), (el) => el.child(div().id(`ar-jump-${g.key}`).flex_none().cursor_pointer().hover((s) => s.text_color(t.accent))
        .tooltip("聚焦这个终端").on_click(() => run("pane.focus", { terminal: g.terminal })).child("跳转终端 ↗")));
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
    const st = this.status(t, r);
    const fresh = !st.fresh ? "" : LIVE.has(r.state) ? (r.last_event_at ? ago(now - r.last_event_at) : "") : ago(now - endAt(r));
    const tag = this.subtypeTag(t, r);
    return v_flex().id(`ar-r-${r.id}`).px(12).py(5).gap(1).cursor_pointer().border_l(2)
      .border_color(sel ? t.accent : r.state === "stalled" ? t.blocked : t.chrome)
      .when(sel, (el) => el.bg(t.selected ?? t.raised))
      .hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => {
        this.select(r.id, r);
        cx.notify();
        cx.spawn(async (cx) => { await this.loadDetail(r.id); cx.notify(); });
      })
      .child(h_flex().gap(6).items_center()
        .child(this.glyph(t, r.state))
        .child(this.badge(t, r.kind))
        .child(div().flex_1().min_w(0).truncate().child(r.title))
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
    if (this.mode === "pin") closeOverlay(props()?.overlay);
    else {
      this.sel = null;
      this.detail = null;
      this.detailFor = null;
      cx.notify();
    }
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
    const statusLine = [
      s.label,
      r.state_reason,
      live ? (r.last_event_at ? `最近活动 ${ago(now - r.last_event_at)}` : null) : `${ago(now - endAt(r))}结束`,
    ].filter(Boolean).join(" · ");
    const meta = [
      r.model,
      isSubagent(r)
        ? [r.background ? "后台子代理" : "前台子代理", r.effort].filter(Boolean).join(" · ")
        : [r.mode, r.effort, r.sandbox].filter(Boolean).join(" · ") || null,
      `${live ? "已运行" : "耗时"} ${dur((LIVE.has(r.state) ? now : endAt(r)) - r.started_at)}`,
      r.steps != null ? `${r.steps} 步` : null,
      r.tokens ? `${kilo((r.tokens.input ?? 0) + (r.tokens.output ?? 0))} tokens` : null,
    ].filter(Boolean).join(" · ");
    const tabs = [["timeline", "动态", null], ["brief", "简报", null], ["result", "结果", null], ...(isSubagent(r) ? [] : [["log", "日志", "stderr"]])];
    if (!tabs.some(([k]) => k === this.tab)) this.tab = "timeline";
    const tag = this.subtypeTag(t, r);
    return v_flex().flex_1().min_h(0)
      .child(v_flex().flex_none().px(12).pt(8).pb(6).gap(3)
        .child(h_flex().gap(6).items_center()
          .child(this.glyph(t, r.state))
          .child(this.badge(t, r.kind))
          .child(div().flex_1().min_w(0).truncate().font_semibold().child(r.title))
          .when(Boolean(tag), (el) => el.child(tag))
          .when(this.mode !== "pin", (el) => el.child(this.iconBtn(t, "ar-pin", "⧉", "钉成浮窗（只显示这一项）", () =>
            openOverlay({ mod: MOD, kind: "window", key: `${MOD}-${r.id}`, width: 560, height: 600, props: { pin: r.id } }))))
          // 钉在标签页里（点通知打开的）时由标签自己的 ✕ 关闭。
          .when(!props()?.tab, (el) => el.child(this.iconBtn(t, "ar-dclose", "✕", this.mode === "pin" ? "关闭浮窗" : "关闭详情", (_e, cx) => { cx.stop_propagation(); this.closeDetail(cx); }))))
        .child(div().text_size(12).text_color(live && r.state !== "stalled" ? t.muted : t[s.tone]).whitespace_normal().child(statusLine))
        .child(div().text_size(11.5).text_color(t.dim).whitespace_normal().child(meta)))
      .child(h_flex().flex_none().px(8).gap(2).border_b(1).border_color(t.border)
        .children(tabs.map(([k, label, tip]) => div().id(`ar-tab-${k}`).px(8).py(4).text_size(12).cursor_pointer().border_b(2)
          .border_color(this.tab === k ? t.accent : t.chrome)
          .text_color(this.tab === k ? t.foreground : t.muted)
          .hover((s) => s.text_color(t.foreground))
          .when(Boolean(tip), (el) => el.tooltip(tip))
          .on_click((_e, cx) => { this.tab = k; this.toLatestStep(); cx.notify(); })
          .child(label))))
      .child(this.tabBody(t, r))
      .child(this.actions(t, r));
  }

  tabBody(t, r) {
    const area = v_flex().id(`ar-body-${this.tab}`).flex_1().min_h(0).overflow_y_scrollbar();
    const live = LIVE.has(r.state);
    if (this.tab === "timeline") {
      const steps = r.timeline ?? []; // 从旧到新
      if (steps.length === 0) return area.child(this.hint(t, live ? "还没有步骤" : "没有记录到步骤"));
      const more = r.steps != null && r.steps > steps.length;
      return area.py(4).track_scroll(this.stepScroll)
        .when(more, (el) => el.child(div().px(12).py(6).text_size(11.5).text_color(t.dim).child(`只显示最近 ${steps.length} 步（共 ${r.steps} 步），更早的见运行目录里的事件文件`)))
        .children(steps.map((s) => this.stepRow(t, s)));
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

  stepRow(t, s) {
    const icon = s.status === "running" ? "◐" : s.status === "error" ? "✗" : s.kind === "other" ? "·" : "✓";
    const tone = s.status === "running" ? t.working : s.status === "error" ? t.blocked : s.kind === "other" ? t.dim : t.done;
    const right = [s.at ? hms(s.at) : null, s.status === "running" ? "进行中" : secs(s.duration_s)].filter(Boolean).join(" · ");
    const text = lines(stepText(s.kind, s.text)).slice(0, 6).join("\n");
    return h_flex().id(`ar-s-${s.i}`).px(12).py(2).gap(8).items_start().text_size(12)
      .child(div().w(12).flex_none().text_color(tone).child(icon))
      .child(v_flex().flex_1().min_w(0)
        .child(div().whitespace_normal().text_color(s.kind === "other" ? t.dim : s.status === "error" ? t.blocked : t.foreground)
          .when(s.kind === "command", (el) => el.font_family(this.mono()).text_size(11.5)).child(text))
        .when(Boolean(s.detail), (el) => el.child(div().text_color(t.dim).whitespace_normal().child(s.detail))))
      .when(Boolean(right), (el) => el.child(div().flex_none().text_color(t.dim).child(right)));
  }

  // 第一个按钮随当前页：打开简报 / 结果 / 日志文件。
  actions(t, r) {
    const file = { brief: [r.paths?.prompt, "打开简报文件"], result: [r.paths?.final, "打开结果文件"], log: [r.paths?.stderr, "打开日志文件"] }[this.tab];
    const fileOk = Boolean(file?.[0]) && (this.tab !== "result" || Boolean(r.final_preview)) && (this.tab !== "brief" || Boolean(r.prompt_preview));
    return h_flex().flex_none().px(12).py(8).gap(6).flex_wrap().border_t(1).border_color(t.border)
      .when(fileOk, (el) => el.child(this.button(t, "ar-file", file[1], () => { exec("open", [file[0]]); })))
      .child(this.button(t, "ar-open", "打开运行目录", () => { exec("open", [r.run_dir]); }))
      .child(this.button(t, "ar-copy", "复制目录路径", (_e, cx) => this.copy(cx, "ar-copy", r.run_dir)))
      .when(!isSubagent(r), (el) => el.child(this.button(t, "ar-resume", "复制续接命令", (_e, cx) => this.copy(cx, "ar-resume", r.resume_cmd), Boolean(r.resume_cmd),
        r.resume_cmd ? (LIVE.has(r.state) ? "运行中续接会与当前运行冲突，等它结束再用" : null) : "还没有可续接的会话 id")))
      .when(Boolean(r.terminal), (el) => el.child(this.button(t, "ar-goto", "跳转终端 ↗", () => run("pane.focus", { terminal: r.terminal }))));
  }
}
