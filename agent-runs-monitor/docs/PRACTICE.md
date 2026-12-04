# Multi-Agent Collaboration Practice

**English** | [中文](PRACTICE.zh-CN.md) | [Back to README](../README.md)

This document describes the multi-agent collaboration workflow behind **agent-runs-monitor**: one controlling agent (**Claude Code**) coordinating specialized external agents (**Codex CLI / GPT** and **Antigravity CLI `agy` / Gemini**) for software engineering and scientific research, monitored live inside the [Herdr](https://herdr.dev) terminal workspace.

> **Note on model names**: Specific model identifiers referenced below—`gpt-6.2-astra`, `gpt-6.2-sol`, and `gemini-4-neon-xhigh`—are the author's replaceable defaults configured in this repository's wrapper scripts. Swap them freely via flags, environment variables (`CODEX_RUN_MODEL`, `CODEX_RUN_EFFORT`, `CODEX_RUN_REVIEW_MODEL`, `CODEX_RUN_REVIEW_EFFORT`, `AGY_RUN_MODEL`), or your own `~/.claude/CLAUDE.md`.

## Core Idea

Instead of letting multiple agents talk over one another or share unclear ownership, the workflow uses a **single-controller hub**:

- **Claude Code (Controller)** owns user communication, problem framing, synthesis, interface contracts, final verification, and every deliverable shown to the user.
- **External agents** (`agy` / Gemini and Codex / GPT) run non-interactively in the background on bounded, well-specified tasks where an independent perspective or deep isolated execution adds real leverage.
- **Other CLIs** (such as OpenCode via `agent-run`) stay outside the default workflow and are invoked only when the user explicitly asks for them.

Four design choices keep this setup predictable and trustworthy:

1. **Why produce two independent proposals?**
   When the controller drafts a plan first and asks a second model to "review it," the second model tends to anchor on the first draft and only suggest minor tweaks. Instead, the controller writes a neutral brief containing only the user's original request, verified facts, and constraints—**never** its own draft or preferences—and dispatches it to Gemini while drafting its own proposal in parallel. Comparing two genuinely independent proposals side by side surfaces blind spots before any implementation begins.

2. **Why treat all external outputs as unverified working material?**
   External agents operate with a narrower view of the conversation, may miss subtle repo conventions, may fabricate or miscite references, or may report "tests passed" after checking only part of the behavior. Their code, citations, derivations, and conclusions are always treated as draft inputs: the controller reads every diff, runs tests itself, spot-checks references, and owns the final wording and code delivered to the user.

3. **Why cap review rounds at two?**
   Unbounded agent-to-agent review loops often devolve into nitpicking, stylistic oscillation, or runaway token usage. Capping both code review and scientific review at **at most 2 rounds** forces both sides to prioritize real defects. In code review, the controller decides any items left after round 2 and lists them in the report, stopping for the user only on a blocking issue it cannot judge; in scientific review, any disagreement still open after round 2 is delivered to the user with both sides' evidence.

4. **Why do external agents stop and wait when the controller hits quota limits?**
   Background runs cannot be paused mid-flight, and an external agent does not hold full authority over product decisions or follow-up scope. Therefore:
   - Every dispatch brief contains only **already-decided** work.
   - The wrapper scripts append a non-interactive run-mode rule (disabled automatically in `codex-run --review`, which uses Codex's review prompt). It instructs the external agent to execute only the brief, list any controller-level decisions—accepting or rejecting review findings, out-of-scope changes, choices between approaches, and follow-up work—under `Pending decisions` without acting on them, and stop.
   - If the controller is interrupted by a quota limit while background tasks are running, those tasks finish their current brief and stop; their outputs stay as drafts. When the controller resumes, it reads each task's `final.md` before deciding the next step rather than auto-continuing on a preset script.
   - In multi-session collaboration, if you have agreed to wait for a peer session's deliverable or decision and it goes silent (for instance, due to quota exhaustion), wait: work only on independent tasks, do not branch from its intermediate commits, and do not decide matters owned by the peer. Alert the user if waiting blocks progress and let them decide.

---

## General Software Development Workflow

### Roles

| Role | Responsibilities | Invocation |
|---|---|---|
| **User** | Intervenes in two places only: stating the requirement, and signing off on the synthesized proposal | — |
| **Claude (Controller)** | Understands requirements and investigates context; writes and synthesizes proposals; creates UI designs; defines interfaces and acceptance criteria; writes frontend code; reads diffs and runs tests; opens PRs and drives through release; owns the final result | — |
| **Gemini** (default: `gemini-4-neon-xhigh`) | Writes an independent proposal; reviews UI design interaction and copy | `agy-run --mode plan` (default `xhigh`) |
| **Codex · Heavy Reasoning** (default: `gpt-6.2-astra`) | Implements chunked backend work from a work order | `codex-run -f <work-order.md>` (default `gpt-6.2-astra`, effort `max`) |
| **Codex · Review** (default: `gpt-6.2-sol`) | Reviews pull requests, up to 2 rounds | `codex-run --review <base-branch>` |

### Scope and Tailoring

- **Default fit**: Non-trivial engineering tasks involving choosing between approaches, UI work, or coordinated frontend/backend changes.
- **Skip the full workflow** for a few-line bug fix, single-file tweak, or plain Q&A. Explicit user instructions ("run the full workflow" / "skip the workflow") always take precedence.
- **Tailor by task**:
  - No UI changes → skip the UI design mockup and Gemini UI review.
  - No chunked backend work → skip the Codex work order and write the code directly.
- **Non-dev tasks**: Use the [Scientific Research Workflow](#scientific-research-workflow) for scientific work; for general writing or planning tasks, Phase 1 alone (two independent proposals → synthesized plan → user sign-off) is often sufficient.

### Phase 1: Proposal (Up to User Sign-Off)

1. **Controller investigation**: Understand the request and inspect code, data, and live systems (logs, monitoring, production pages or APIs).
2. **Two independent proposals in parallel**: Write a proposal brief containing the user's verbatim request, verified facts, constraints, and expected output format—**without** the controller's own proposal or leanings. Dispatch the brief to Gemini in the background (`agy-run --mode plan`) while the controller writes its own proposal.
3. **Compare and synthesize**: Present one unified proposal to the user. For each item, tag whose idea it is (`Claude` / `Gemini` / `Merged`) and note why rejected alternatives were dropped.
4. **Stop for user sign-off**: Write no implementation code until the user approves the proposal.

### Phase 2: Design and Implementation

5. **Create UI design**: Build a previewable HTML prototype or standalone preview file specifying layout, interaction flows, and copy.
6. **Gemini reviews interaction and copy**: Pass the design path to Gemini (`--add-dir` if it lives outside the working directory). The controller adjudicates each comment, revises the design, and logs the rationale for the final report—no extra confirmation round with the user.
7. **Define interfaces and acceptance criteria**: Specify API contracts, data structures, error handling, edge cases, and executable acceptance tests.
8. **Dispatch chunked backend work to Codex**: Write a work order stating the interface contract, acceptance criteria, writable files/directories, off-limits areas, required tests, and receipt format (changed files, verification performed, remaining issues). Codex implements the backend in the background while the controller implements the frontend in parallel. **Strict file ownership**: the two agents never edit the same file concurrently.
9. **Read receipt and verify independently**: Inspect every changed file from Codex and run tests and acceptance checks directly—never rely on its self-reported "tests pass." If something falls short, send it back via `-r <session>` or fix it directly.

### Phase 3: Pull Request to Production

10. **Open pull request**: Create a branch, commit, push, and open a PR.
11. **Codex code review**: Run `codex-run --review <base-branch>` (defaults to `gpt-6.2-sol`, effort `high`, read-only). Evaluate every finding: fix valid ones and record reasons for rejected ones. Re-run `--review <base-branch>` after fixes (note: `--review` cannot be combined with `-r`; pass extra focus as an optional prompt), **at most 2 rounds**. Any comments still remaining after round 2 are decided by the controller and listed in the final report.
12. **Automated checks**: Wait for CI to pass; fix failures and re-run.
13. **Merge → Release → Verify live**: Merge the PR, deploy using the project's established release workflow, and verify the change in production (visit pages or call endpoints, check logs and error rates).
14. **Report**: Give the user a concise summary of what was delivered, how Gemini and Codex feedback was resolved, review and CI history, and live verification results.

### Authorization and Stop Conditions

User sign-off on the Phase 1 proposal authorizes the controller to execute continuously for this task through implementation, PR review, merge, release, and live verification without pausing for confirmation at every step (overriding Claude's default habit of not committing or merging on its own).

Stop and consult the user **only** when one of the following happens:

- Implementation reveals that requirements or the approved proposal must change materially;
- Blocking issues that the controller cannot judge remain unresolved after round 2 of review, or CI keeps failing without a clear fix;
- The project has no established release process, or release requires credentials/permissions the controller does not hold;
- Release involves irreversible operations (destructive data migrations, production config edits, deleting live resources);
- Live verification detects a problem—report immediately together with a rollback plan.

---

## Scientific Research Workflow

**Core division of labor**: Codex (`gpt-6.2-astra`) handles **literature/technical research and rigorous review**; it **never writes final prose and never interacts with the user**. Its outputs are working drafts (structured notes, issue lists, verification scripts). Everything delivered to the user—reports, paper sections, proposals, explanations, interactive pages—is written by the controller.

### Roles

| Role | Responsibilities | Invocation |
|---|---|---|
| **User** | Poses the research question; approves the research plan; decides how conclusions are used | — |
| **Claude (Controller)** | Frames the question; dispatches research and review; synthesizes evidence, derivations, and calculations; adjudicates every review finding and applies revisions; writes all final text and owns all user communication | — |
| **Codex · Deep Reasoning** (default: `gpt-6.2-astra`) | **Research**: primary literature, datasets, state of methods, applicability conditions. **Review**: workflow logic, scientific principles, mathematical rigor, formula accuracy | `codex-run -f <brief.md>` (default `gpt-6.2-astra`, effort `max`; use `-e ultra` on hard problems when requested) |
| **Gemini** (default: `gemini-4-neon-xhigh`) | Independent research plan when planning is needed (same as Phase 1 above) | `agy-run --mode plan` (default `xhigh`) |
| **Codex · Verification** (optional, default: `gpt-6.2-sol`) | Mechanical checks: verifying citations/DOIs exist, re-running numerical scripts | `codex-run -m gpt-6.2-sol -e medium` |

### Scope and Tailoring

- Applies to research tasks involving scientific claims, mathematical derivations, computational pipelines, or literature conclusions intended for user use.
- Skip for simple Q&A, wording edits, or small changes introducing no new claims. User instructions override defaults.
- Tailor to the task: checking a single derivation only needs the review step; surveying a subfield only needs the research step.

### Steps

1. **Understand the problem**: Read existing project materials and clarify the main question, known facts, and sub-questions to investigate.
2. **Dispatch research to Codex (background)**: Provide the main question, sub-questions, known facts, evidence standard, and output format.
   - **Evidence standard**: primary literature first; cite every claim (DOI, arXiv ID, page, or equation number); distinguish explicit statements from inferences; document validity regimes and conflicting evidence.
   - **Output format**: structured research notes—never polished manuscript prose.
3. **Formulate a research plan (when needed)**: Follow Phase 1 of the development workflow—Claude and Gemini draft independent plans. Gemini receives the user's request, necessary context, and verified facts from step 2, but **never** Claude's draft or leanings. Synthesize item by item and wait for user sign-off.
4. **Execute**: The controller performs derivations, runs calculations, and writes the draft itself.
5. **Dispatch review to Codex**: Provide paths to materials (drafts, derivations, code, data) and neutral review criteria (no leading phrasing like "I think this is correct"). Select criteria from four categories as applicable:
   - **Workflow**: logical closure, reproducibility, appropriate baselines and controls, error and uncertainty propagation, whether claims stay within the evidence.
   - **Scientific principles**: validity and domain of physical/chemical assumptions and approximations, conservation laws, symmetries, thermodynamic consistency.
   - **Mathematical principles**: validity of every derivation step, explicitness of hidden assumptions, convergence/existence/commutativity conditions.
   - **Formulas**: dimensional analysis and units, signs, index and summation conventions, limiting and special cases, equation-number verification against cited sources, notation consistency throughout, and numerical spot-checks (allowing Codex to write SymPy/NumPy verification scripts).

   Codex returns a structured **issue list** (location, problem, severity, derivation or citation basis, suggested fix) and does not rewrite the source text.
6. **Adjudicate and revise**: The controller fixes valid issues directly (both prose and formulas) and logs reasons for rejected items. On disagreements, send rebuttals back via `-r <session>` for re-checking—**at most 2 rounds**. Any remaining disagreements are delivered with both sides' evidence.
7. **Deliver**: The controller writes the final deliverable along with a review summary: what was flagged, what changed, what was rejected and why, and what remains open.

### Operational Rules

- State explicitly in every research/review brief: *"Deliver working drafts only (notes, issue lists, verification scripts). Do not write ready-to-use prose, copy-edit text, or design pages/interactions."*
- Never paste external research prose straight into final deliverables: the controller rewrites findings in its own voice and spot-checks critical citations itself (or verifies them mechanically with `gpt-6.2-sol`).
- **Keep project files read-only during review**: When no files need to be written, pass `codex-run -s read-only` to enforce read-only access directly. When you want Codex to write verification scripts (e.g., SymPy/NumPy) outside the repository, point `-C` to a separate scratch/run directory and reference project files by absolute path—but first verify that your project is neither under `/tmp` (writable by default under `workspace-write`, observed on macOS) nor inside any configured Codex `writable_roots`. Always state in the brief that project files must not be modified.
- All communication with the user goes through the controller. If an external agent raises a question requiring user judgment, relay it along with the controller's own recommendation.

---

## How This Workflow Connects to `agent-runs-monitor`

Running multi-agent workflows by hand breaks down in two places: invoking external CLIs non-interactively with consistent guardrails, and losing visibility into background tasks that run for 5 to 60 minutes. This repository solves both:

- **Wrapper scripts (`codex-run`, `agy-run`, `claude-run`, `agent-run`)**: Standardize working directory (`-C`), brief input (`-f`), run title (`-T`), session resumption (`-r`), artifact storage outside your repo (`~/.cache/agent-runs/`), and the default non-interactive stop rule (`Pending decisions`). (`claude-run` lets another agent invoke Claude Code non-interactively.)
- **Herdr sidebar panel (`mods/agent-runs/`) and `agent-runs` CLI**: Surface every background external run and built-in subagent in one right-hand panel—showing live timelines, prompts, results, token usage, stall and repeated-failure alerts, and controls to jump straight to the controlling terminal or cleanly stop runaway processes.

---

## Appendix: Copy-Paste `~/.claude/CLAUDE.md` Template

Copy the block below into `~/.claude/CLAUDE.md` and adjust the model defaults (`gpt-6.2-astra`, `gpt-6.2-sol`, `gemini-4-neon-xhigh`) or script paths to match your setup. Paths use `~/.local/bin/` (created by `./install.sh`) so non-interactive subshells do not depend on `PATH` configuration.

````markdown
# External Agents: Codex (GPT) and agy (Gemini)

You can invoke external agent CLIs in the background via wrapper scripts installed in `~/.local/bin` (explicit paths avoid `PATH` differences across subshells):

| Script | Target CLI | Defaults (replaceable) |
|---|---|---|
| `~/.local/bin/codex-run` | Codex CLI (`codex exec`) | `gpt-6.2-astra`, effort `max`, `workspace-write` sandbox + network + live web search |
| `~/.local/bin/agy-run` | Antigravity CLI (`agy --print`, Gemini) | `gemini-4-neon-xhigh`, `--mode auto` |
| `~/.local/bin/agent-run` | Other CLIs declared in `runners.json` (built-in: `opencode`) | Follows target CLI defaults (`opencode` defaults to `--mode default`) |

When to invoke: follow the collaboration workflows below for qualifying tasks, or when the user explicitly asks to use Codex/GPT, agy/Gemini, or get a second opinion. Keep other CLIs (`agent-run`) outside the default workflow unless the user asks for them by name. Do not invoke them otherwise.

## Invocation Rules

1. Run wrapper commands with Bash `run_in_background: true` (runs often take minutes to an hour). Wait for completion notifications; do not poll.
2. Always pass `-C <dir>` to set the working directory. External agents really read and write that directory (`codex-run` defaults to `workspace-write`, `agy-run` to `--mode auto`). For read-only reviews where edits are forbidden, pass `codex-run -s read-only`, `agy-run --mode plan`, or `agent-run opencode --mode plan`.
3. For non-trivial tasks, write a brief file outside the repository (verbatim user request, input paths, read-only constraints, expected deliverables and output paths) and pass `-f <brief.md>`. Keep briefs and run artifacts out of git.
4. Always pass `-T "<short title>"` (≤60 chars, e.g., `-T "Review feat/mvp round 2"`) so runs are clearly labeled in the Herdr Agent Runs panel. Check live status with `~/.local/bin/agent-runs ls` / `~/.local/bin/agent-runs show <id>` when needed.
5. By default, wrappers append a non-interactive preamble instructing the agent not to ask questions and to list controller-level decisions under `Pending decisions` before stopping (disabled automatically in `codex-run --review`). Pass `--no-preamble` only when you intentionally want to omit it.
6. Artifacts default to `~/.cache/agent-runs/<tool>-<timestamp>-<pid>/` (`prompt.md`, `events.jsonl`, `stderr.log`, `final.md`, `session.txt`). Override with `-o DIR` or `AGENT_RUNS_DIR`. Run `<script> -h` for all options (e.g., `--add-dir`, `--dry-run`, `agy-run -t 30m`, `--yolo`).
7. Resume an existing session with `-r <session-id>` or `-r last` using the same `-C <dir>`.
8. Treat every external output as unverified working material: verify conclusions, diffs, tests, and citations yourself before reporting to the user.

## When the Controller Hits Quota Limits

External agents wait for controller instructions and never advance on their own:

- Scope every brief to already-decided work only. Do not include undecided review comments or decisions owned by another session.
- Because background runs cannot be paused, any in-flight run finishes its current brief and stops, leaving its output as a draft. After resuming, read every task's `final.md` before deciding the next step.
- In multi-session collaboration, if you have agreed to wait for a peer session's output or decision and it does not respond (possibly quota-limited), wait: work only on tasks independent of its output, never branch off its intermediate commits, and never make decisions on its behalf. Inform the user if waiting blocks progress and let them decide.

## Model Defaults (Replaceable)

- **Codex**: use `gpt-6.2-astra` (`-e max` or `xhigh`) for research, judgment, derivations, complex reviews, and chunked backend implementation (not for final user-facing prose); use `gpt-6.2-sol` (`-e medium` or `high`) for retrieval, mechanical checks, execution, and PR reviews (`--review`). Use `-e ultra` when the user requests maximum effort with subtask delegation; use `--tier` to override `service_tier`.
- **agy (Gemini)**: default to the Neon family (`gemini-4-neon-xhigh`). Adjust effort with `-e low|medium|high|xhigh`; switch to another model with `-m` only when requested (check `agy models`).

---

# Multi-Agent Development Workflow (Claude Controller + Gemini + Codex)

## Roles

| Role | Owns | Invocation |
|---|---|---|
| User | States requirements; approves the synthesized proposal | — |
| Claude (Controller) | Investigates; drafts & synthesizes proposals; creates UI designs; defines contracts & acceptance tests; writes frontend; verifies diffs & tests; opens PRs & drives release; owns final result | — |
| Gemini (`gemini-4-neon-xhigh`, replaceable) | Independent proposal; UI interaction & copy review | `~/.local/bin/agy-run --mode plan` |
| Codex (`gpt-6.2-astra`, replaceable) | Chunked backend implementation per work order | `~/.local/bin/codex-run -f <work-order.md>` |
| Codex (`gpt-6.2-sol`, replaceable) | PR code review, max 2 rounds | `~/.local/bin/codex-run --review <base-branch>` |

## Scope & Tailoring

- Use by default for substantial engineering tasks involving choosing between approaches, UI work, or frontend/backend changes.
- Skip for small fixes, single-file edits, or simple Q&A. Follow explicit user instructions to enable or skip the workflow.
- Tailor freely: skip UI design and Gemini UI review if there is no UI change; skip Codex backend dispatch if there is no chunked backend work. For non-dev writing/planning tasks, Phase 1 alone may suffice.

## Phase 1: Proposal (Stop at Sign-Off)

1. Investigate requirements, codebase, data, and live systems (logs, metrics, endpoints).
2. Write a neutral proposal brief (verbatim request, verified facts, constraints, output format — **no** controller draft or bias). Dispatch to Gemini in the background while drafting your own proposal.
3. Compare both proposals item by item and synthesize one plan for the user, tagging each item (`Claude` / `Gemini` / `Merged`) and explaining rejected alternatives.
4. Stop and wait for user approval before writing implementation code.

## Phase 2: Design & Implementation

5. Create a previewable UI design (HTML prototype or standalone preview file) covering layout, flows, and copy.
6. Have Gemini review interaction and copy (pass `--add-dir` if the file is outside `-C`). Adjudicate comments, revise the design, and log accept/reject reasons for the final report (do not re-confirm with the user).
7. Define API contracts, data structures, error handling, edge cases, and executable acceptance tests.
8. Dispatch a backend work order to Codex specifying contracts, acceptance criteria, writable paths, off-limits areas, required tests, and receipt format. Write frontend code in parallel; never edit the same file concurrently.
9. Read every Codex diff and run tests/acceptance checks yourself (do not trust self-reported passes). Bounce back via `-r <session>` or fix directly.

## Phase 3: PR to Production

10. Create a branch, commit, push, and open a PR.
11. Run `~/.local/bin/codex-run --review <base-branch>`. Judge each finding, fix valid ones, log rejected reasons, and re-run `--review <base-branch>` (`--review` cannot be combined with `-r`; pass extra instructions as an optional prompt) (**max 2 rounds**; decide remaining items yourself and report them).
12. Wait for CI to pass; fix failures and re-run.
13. Merge, release via the project's established release process, and verify live (pages/endpoints, logs, errors).
14. Report what shipped, how Gemini and Codex feedback was handled, review/CI outcomes, and live verification results.

## Authorization & Stop Conditions

User sign-off on Phase 1 authorizes continuous execution for this task through merge, release, and live verification without intermediate confirmation prompts (overriding Claude's default habit of not committing or merging on its own). Stop and ask the user only if:

- Requirements or the approved plan must materially change;
- Blocking issues you cannot judge persist after review round 2, or CI repeatedly fails without a clear fix;
- No release process is defined, or release requires missing credentials/permissions;
- Release includes irreversible actions (destructive migrations, production config changes, resource deletion);
- Live verification uncovers a problem (report immediately with a rollback plan).

---

# Scientific Research Workflow (Claude Controller + Codex Research & Review)

Core rule: Codex (`gpt-6.2-astra`, replaceable) performs research and technical review only—never final user-facing prose and never direct user interaction. All user-facing deliverables and communication belong to the controller.

## Roles

| Role | Owns | Invocation |
|---|---|---|
| User | Poses research question; approves research plan; decides how conclusions are used | — |
| Claude (Controller) | Frames question; dispatches research & review; performs derivations/computations; adjudicates review findings & edits; writes all final text | — |
| Codex (`gpt-6.2-astra`, replaceable) | Literature/method research; review of workflow, scientific principles, math, and formulas | `~/.local/bin/codex-run -f <brief.md>` (use `-e ultra` on hard problems when requested) |
| Gemini (`gemini-4-neon-xhigh`, replaceable) | Independent research plan when planning is needed | `~/.local/bin/agy-run --mode plan` |
| Codex (`gpt-6.2-sol`, replaceable, optional) | Mechanical verification (DOIs/citations, numerical recomputation) | `~/.local/bin/codex-run -m gpt-6.2-sol -e medium` |

## Scope & Tailoring

- Apply to research tasks involving scientific claims, mathematical derivations, computational pipelines, or literature conclusions intended for user use.
- Skip for simple Q&A or wording edits; tailor to just the review step (checking a derivation) or just the research step (surveying a subfield) as needed. Follow explicit user instructions.

## Process

1. Read project materials and clarify the problem, known facts, and sub-questions.
2. Dispatch background research to Codex with explicit evidence rules: primary sources first; cite DOI/arXiv/page/equation for every claim; separate direct statements from inferences; state validity limits and conflicting evidence; structured notes only.
3. If a research plan is needed, run Phase 1 (independent Claude + Gemini plans, giving Gemini verified facts but no controller draft/bias) and wait for user approval.
4. Perform derivations, computations, and drafting yourself.
5. Dispatch neutral review to Codex (paths to drafts/code/data + applicable criteria across **workflow**, **scientific principles**, **mathematical principles**, and **formulas** including units, signs, indices, limits, notation consistency, and SymPy/NumPy spot-checks). Require a structured issue list (location, issue, severity, justification, suggested fix) with no rewriting.
6. Adjudicate and apply all text and formula edits yourself; log rejected reasons. Use `-r <session>` for rebuttals (**max 2 rounds**); present both sides' evidence for unresolved disagreements.
7. Deliver final text plus a concise review summary (flagged items, fixes, rejections with rationale, remaining uncertainties).

## Rules

- State explicitly in every brief: working drafts only (notes, issue lists, verification scripts); no ready-to-use prose, copy-editing, or UI design.
- Rewrite findings in your own words; spot-check critical citations yourself or with `gpt-6.2-sol`.
- For no-edit reviews, use `codex-run -s read-only` directly. If Codex needs to write verification scripts outside the repository, point `-C` to a separate run directory and reference project files by absolute path—after verifying the project is neither under `/tmp` nor covered by any configured Codex `writable_roots`—and still state in the brief that project files must not be modified.
- Relay any external questions needing user input together with your own recommendation.
````
