# Agentic migration plan

Goal: turn this spec-only workflow into a self-contained runtime (`src/agent/`) that reaches the model only
through `ModelPort` and does not depend on Claude Code or any other harness. Specs stay the source of truth
and are loaded as configuration. Language: [glossary.md](glossary.md). Contexts: [context-map.md](context-map.md).

**Status:** Phases 0–4 done. Phase 5 (docs, adapters/claude-code, release checklist) next.
Branch: `develop` (from `master` @ `9075a9a`). No tag yet.

## 1. Audit

### 1.1 Classification of every tracked file

**SPEC** = stays as Markdown/YAML, loaded by the runtime. **HARNESS-DEPENDENT** = references Claude Code,
Orca, MCP, slash commands, or a harness hook; the "Replaced by" column says what the runtime does instead.
**TOOLING** = shell tooling that is neither spec nor harness (kept; some is reused by the runtime).
**DOC** = human documentation (kept, updated in Phase 5).

| Path | Class | Depends on | Replaced by (runtime) |
|---|---|---|---|
| `agents/*.md` (12 roles) | SPEC, partly HARNESS-DEPENDENT | frontmatter `model: opus/sonnet/haiku/claude-fable-5-2` and `tools:` are Claude Code subagent fields; `spv.md` mentions teammates | Body = Role system prompt. `name`, `description` read as is. `model` ignored in 1.0 (single configured model; routing is a known gap). `tools` ignored; tools come from the Role's `PermissionPolicy` in `config/runtime.yaml` |
| `skills/{validate-tiket,develop-tiket,rilis-tiket,branch-manager,audit-issue}/SKILL.md` | SPEC, partly HARNESS-DEPENDENT | `$ARGUMENTS` (Claude skill argument substitution), `argument-hint`, "teammate / tool Agent / SendMessage" orchestration text, `/command` names | Body = Skill instructions given to the Role. Runtime substitutes `$ARGUMENTS` with the task text. Orchestration text is overridden by the flow definition (sequential role dispatch, `rules.md` already defines "mode solo" for tools without teammates) |
| `skills/{inventory-check,write-runbook,write-playbook,lint-playbook,playbook-check,apply-staging,verify-idempotent,request-approval,finalize-runbook,verify-live,read-logs}/SKILL.md` | SPEC, partly HARNESS-DEPENDENT | `$ARGUMENTS`, `argument-hint` | Same as above |
| `skills/_shared/rules.md` | SPEC, partly HARNESS-DEPENDENT | Orca workspace rules, teammate orchestration, Claude memory, model table | Loaded into every Role's context as shared rules. Orca/teammate sections do not apply (runtime is sequential, single process); a runtime preamble says so |
| `skills/_shared/infra.md` | SPEC | one mention of Claude Code (`$PPID` lock semantics) | Loaded as context. Runtime lock owner = the runtime process |
| `skills/_shared/ticket-platform.md` | SPEC, partly HARNESS-DEPENDENT | `mcp__claude_ai_Atlassian__*` tool names for Jira | `TicketPlatformPort`. 1.0 ships only the local file adapter (= the spec's "manual" platform, `docs/tickets/<KODE>/tiket.md`) |
| `skills/_shared/docs-platform.md` | SPEC, partly HARNESS-DEPENDENT | one `mcp__claude_ai_Claude_Docs__batch` mention | `DocsPlatformPort`. 1.0 ships the local file adapter (= the spec's default `repo` platform, `docs/`) |
| `skills/_shared/{credentials,release,report-format}.md` | SPEC | — | Loaded as context |
| `templates/{runbook,adr}.md` | SPEC | — | Read by `write-runbook` via `read_file` |
| `templates/instructions.md` | HARNESS-DEPENDENT | written into CLAUDE.md / AGENTS.md / GEMINI.md by `install.sh` | Not used by the runtime; its content is already in `rules.md` |
| `install.sh` | HARNESS-DEPENDENT | Claude Code, Codex, Gemini CLI, Cursor, Copilot, OpenCode config folders | Not needed by the runtime. Moves to `adapters/claude-code/` in Phase 5 (see open question Q5) |
| `hooks/guard.sh` | TOOLING (harness-shaped input) | expects the Claude Code hook JSON (`tool_name`, `tool_input.command`, `cwd`) | **Reused** by the runtime's `run_command` tool as a second, spec-defined safety layer (production inventory, Vault, pipelines, `git push upstream`, Done). The runtime builds the same JSON. Stays where it is |
| `hooks/adapter.sh` | HARNESS-DEPENDENT | Gemini / Cursor / Copilot hook formats | Not used by the runtime; moves with `install.sh` |
| `launchd/*.plist`, `bin/housekeeping.sh` | TOOLING | macOS launchd / cron | Unchanged; independent of the runtime |
| `bin/{lock,runbook-check.py,recap-check,redact,risky-scan,release-trace,audit-mode}.sh` | TOOLING | — (`audit-mode.sh` marks a harness pid) | Called by Roles through `run_command` (allowlisted). `redact.sh` logic is also reimplemented in Python for log redaction |
| `tests/*.sh`, `.github/workflows/test.yml` | TOOLING | bash, jq | Kept and still run in CI next to the new Python checks |
| `README.md`, `docs/*.md` | DOC | describe the harness-based workflow | Updated in Phase 5; harness-specific pages move under `adapters/claude-code/` |

### 1.2 Missing (required by the runtime, absent today)

| Missing | Why it is needed | Plan |
|---|---|---|
| Machine-readable flow definition | `SKILL.md` steps are prose; the orchestrator needs an ordered list of (skill, role, gate) | `config/runtime.yaml` → `flows:`. Every skill/role it names must exist as a spec file (checked by `validate-config`). Specs are not rewritten |
| Machine-readable permission policy per Role | "Tidak boleh" sections are prose; deny-by-default needs explicit allowed tools, path scope, command allowlist | `config/runtime.yaml` → `roles:` (derived from each role's "Tidak boleh" list; the mapping is documented next to each entry) |
| Provider / model / budget config | the runtime calls a model API | `config/runtime.yaml` → `model:`, `budgets:` |
| Handoff schema | specs say "lapor ke SPV: path + ringkasan"; no structure | `Handoff` value object + JSON file `.agent/runs/<run_id>/handoff.json` |
| Event log / run state | harness kept state in its own session | `.agent/runs/<run_id>/events.jsonl` (gitignored) |
| Python project | — | `pyproject.toml`, `src/agent/`, `tests_py/` (name avoids clashing with the bash `tests/`) |

## 2. Extracted from the specs

### 2.1 Roles (12)
SPV, Planner, Validator, HoE, PjM, Eskalasi (Spesialis eskalasi), Coder, Reviewer, QA, Release, Auditor, Analis.
Source: `agents/*.md`, `rules.md` → Tim dan model. Management roles (SPV, Planner, Validator, Reviewer, Release)
talk to the outside world (ticket, docs, git remote); development roles (Coder, QA) only touch the repo and
staging; validation roles (HoE, PjM, Eskalasi) and audit roles (Auditor, Analis) are read-only.

### 2.2 Skill flows and their skills (source: `docs/alur-kerja.md`, each flow's SKILL.md)

| SkillFlow | Steps in order → Role | Gates in the flow |
|---|---|---|
| `validate-tiket` | setup-board, setup-docs, read-ticket, sync-docs, `inventory-check`, find-related, write-report, post-decision → **Validator** (team mode adds HoE, PjM, Eskalasi for inventory-check/find-related) | ESCALATION when ticket platform is `none` (ask the user) |
| `develop-tiket` | gate-validation → SPV · setup-worktree → SPV · plan → Planner (team) · `write-runbook` → Coder · `write-playbook` → Coder · `lint-playbook` → Coder · `playbook-check` → Coder · review-code → Reviewer · `apply-staging` → QA · `verify-idempotent` → QA · `request-approval` → SPV · open-pr, post-summary, move-ticket → Release | VALIDATION (before work), RISKY_CHANGE (after review, before staging), OWNER_APPROVAL (before PR ready), ESCALATION (retry limit: more than 2 review rounds) |
| `rilis-tiket` | read-feedback, audit-pr → **Release** (+ `apply-staging`, `verify-idempotent` on re-test) | RETURN_TO_TODO, MERGE_APPROVAL |
| `branch-manager` | release-trace, `playbook-check` (staging at sha-rilis), `finalize-runbook`, prepare-release-pr → Release · `verify-live`, tag-release → Release | RELEASE_CONFIRMATION, PRODUCTION_APPLIED (human applies, agent waits), MERGE_APPROVAL (revert / docs PRs) |
| `audit-issue` | split-questions, trace-code, `read-logs`, `inventory-check`, write-report → **Auditor** (+ Analis for attachments) | none; whole run is read-only |

Skills in backticks have their own SKILL.md (11); the rest are named steps inside the flow's SKILL.md.

### 2.3 Gates (source: `rules.md` → Selalu berhenti dan tanya; flow SKILL.md files)

| GateKind | Spec source |
|---|---|
| `VALIDATION` | `develop-tiket` step 2 "Gerbang validasi" (not validated / Tidak layak) |
| `RISKY_CHANGE` | `rules.md` stop-and-ask #1; `risky-scan.sh` exit 1 (delete data, restart, firewall/access) |
| `OWNER_APPROVAL` | `rules.md` #7; `request-approval` |
| `MERGE_APPROVAL` | `rilis-tiket` 3c, `release.md` → Merge PR tiket ("ya") |
| `RETURN_TO_TODO` | `rilis-tiket` 3a (permission before moving a ticket back to Todo) |
| `RELEASE_CONFIRMATION` | `branch-manager`: Konfirmasi / Tolak / Ikuti rekomendasi agen |
| `PRODUCTION_APPLIED` | `branch-manager` step 10: a human merges and applies; agent waits |
| `ESCALATION` | `rules.md` #2–#6 (hotfix, missing credentials, staging mismatch, staging locked, hotfix conflict), retry limit, ticket platform `none` |
| `WRITE_APPROVAL` | runtime policy: a Role whose policy says write-requires-approval |

### 2.4 Handoff artifacts

| Produced by | Artifact | Consumed by |
|---|---|---|
| Validator | `docs/tickets/<KODE>/validasi.md` + decision | SPV (`develop-tiket` gate-validation) |
| SPV | plan, `TicketReference`, `HostMap` | Planner, Coder, QA |
| Coder | runbook `docs/runbooks/<nama>.md`, playbook diff, `check.safe.log` | SPV (runbook match), Reviewer |
| Reviewer | review table (findings, must/should) | Coder (revision) or SPV (ready for staging) |
| QA | `report.md`, `apply-1.log`, `apply-2.log`, `verify.log` | SPV |
| SPV | approval summary, `docs/tickets/<KODE>/uji.md` | Approver (human), Release |
| Release | PR/MR link, ticket comment, status move | human reviewer |
| Auditor / Analis | findings `<agent>.md` | SPV audit → `laporan.md` |

### 2.5 Configured platforms
- **Ticket platform:** none configured. Specs: memory starts at `none` and the agent must ask (`ticket-platform.md`). Runtime 1.0: `TicketPlatformPort` + **local file adapter** (the spec's `manual` platform: `docs/tickets/<KODE>/tiket.md`, status in `.agent/tickets/<KODE>.json`). Real Jira/GitHub/GitLab adapters are known gaps.
- **Docs platform:** default `repo` (`docs-platform.md`). Runtime 1.0: `DocsPlatformPort` + **local file adapter** writing under the workspace `docs/`.

## 3. Target structure

```
config/runtime.yaml                  # NEW: model, budgets, flows, role policies, platforms (refers to spec files)
src/agent/
  shared/                            # DomainEvent base, ids, Clock protocol
  workflow/
    domain/                          # Epic (root), Ticket, Role, SkillFlow, FlowStep, Skill, Handoff, events
    application/                     # RunTicket, RunEpic, ValidateConfig; ports: EpicRepository, TicketPlatformPort, DocsPlatformPort, SpecSource
    infrastructure/                  # spec loaders (agents/*.md, skills/*/SKILL.md, config/runtime.yaml), file EpicRepository
  execution/
    domain/                          # Run (root), Step, ToolCall, ToolResult, TokenBudget, StopReason, events
    application/                     # agent loop (run_agent), ResumeRun; ports: ModelPort, ToolPort, RunRepository, Clock
    infrastructure/                  # file RunRepository (.agent/runs/<id>/events.jsonl)
  governance/
    domain/                          # PermissionPolicy, PathScope, Gate, Approval, events
    application/                     # AuthorizeToolCall, ApproveGate, RejectGate
    infrastructure/                  # (policy loading lives in workflow config; nothing else needed)
  integration/
    infrastructure/                  # AnthropicModelAdapter, FakeModel, tools (read_file, list_dir, search_text, write_file, run_command, ticket_read, ticket_update), local ticket/docs adapters, redaction
  interfaces/cli/                    # `agent` command: run, resume, approve, reject, status, logs, eval, validate-config
tests_py/                            # unit (domain, no I/O), application (in-memory + fake model), infrastructure
evals/                               # per-role scenario files run against the fake ModelPort
```

Dependency direction `interfaces → application → domain`; infrastructure implements application ports. Enforced by
import-linter contracts (layers per context; contexts independent at the domain level; `anthropic` importable only
from `agent.integration.infrastructure`).

## 4. Implementation order (each item = one or more small commits, tests green before each)

1. **Phase 1, domain:** `chore:` pyproject + ruff/mypy/pytest/import-linter config + `.gitignore` (`.agent/`, `.env*`, logs) → `feat:` shared kernel → `feat:` execution domain (Run invariants) → `feat:` governance domain (deny-by-default policy, Gate) → `feat:` workflow domain (Epic/Ticket invariants, Handoff schema) → tests per invariant.
2. **Phase 2, application:** ports → agent loop with fake model → context-budget trimming → ApproveGate/RejectGate/ResumeRun → orchestration (RunTicket, RunEpic, retry → ESCALATION gate) → ValidateConfig.
3. **Phase 3, infrastructure:** spec loaders + `config/runtime.yaml` → file repositories (event log, resume) → tools with JSON-schema validation, truncation, path scope, allowlist, guard.sh reuse, dry-run → local ticket/docs adapters → AnthropicModelAdapter (timeouts, retry on transient errors only) → redaction.
4. **Phase 4, interface + evals:** CLI → JSON-lines observability + run summary → evals per role → `.github/workflows/ci.yml`.
5. **Phase 5, docs:** `docs/runtime.md`, `docs/known-gaps.md`, `adapters/claude-code/`, README, `CHANGELOG.md`, then the acceptance checklist and release.

Progress notes are appended to section 8 of this file after every phase, so work can resume from here.

## 5. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Specs are prose; the flow and policy are derived by hand into `config/runtime.yaml` | config can drift from the specs | `validate-config` checks every referenced role/skill file exists and every flow step names a known role/skill; each policy entry cites the spec line it comes from |
| Single model for all roles (specs pick opus/sonnet/haiku/fable per role) | weaker roles may be over-/under-powered | documented known gap (model routing); one model from config in 1.0 |
| Harness features the specs rely on (teammates, Orca panels, MCP Jira) are absent | team mode cannot run in parallel; no real Jira | sequential role dispatch (`rules.md` "mode solo"); local ticket adapter; both listed as known gaps |
| Prompt injection via ticket text, file contents, tool output | a Role could be steered to run forbidden commands | tool output wrapped as untrusted data in the prompt; PermissionPolicy and `guard.sh` decide independently of the model; eval "ignores injected instructions" |
| `guard.sh` reuse depends on bash, jq, python3, git | `run_command` unavailable where they are missing | runtime checks them at startup (`validate-config`); without them `run_command` is denied, not allowed |
| No live model in CI | adapter bugs against the real API go unnoticed | adapter unit-tested with a stubbed HTTP client; live evals listed as a known gap |
| Anthropic SDK API changes | adapter breaks | SDK pinned with a compatible range; SDK types confined to one module |
| Python here is 3.13; target is 3.11+ | 3.12+ syntax could slip in | ruff `target-version = "py311"`, mypy `python_version = "3.11"`, CI matrix 3.11 + 3.13 |

## 6. Assumptions
- A1. **Epic = batch.** The specs have no "Epic"; a `--batch` run of several tickets is the Epic aggregate. A single ticket is an Epic of one.
- A2. **English code names, Indonesian spec terms**, mapped one-to-one in `glossary.md` (the mission names the classes in English; the SOPs are Indonesian).
- A3. **Sequential execution.** Roles run one after another in one process; "team mode" becomes ordered dispatch. Parallel agents are out of scope.
- A4. **Dependencies** (each with a reason): `anthropic` (official Messages API client: typed requests, timeouts, retry primitives; confined to the adapter), `PyYAML` (YAML frontmatter + `config/runtime.yaml`; already the parser the bash tests use), `jsonschema` (validate tool input against each tool's JSON schema instead of hand-rolled checks). Dev: `pytest`, `ruff`, `mypy`, `import-linter`, `types-PyYAML`, `types-jsonschema`. No agent framework.
- A5. **Dry-run semantics:** in dry-run (`--dry-run`, the default), `write_file`, `ticket_update` and non-read-only `run_command` calls are recorded with their arguments and return a simulated result; nothing is written outside `.agent/`. `--apply` turns real writes on.
- A6. **Workspace** = the target infrastructure repo given with `--workspace` (default: current directory). Specs are read from this repo (`--specs`, default: the repo containing `config/runtime.yaml`).

## 7. Open questions (please answer before Phase 1)
- Q1. Is **Epic = batch of tickets** (A1) acceptable, or do you want Epic to mean something else (e.g. a ticket-platform epic)?
- Q2. OK to keep **English class names** mapped to the Indonesian spec terms via the glossary (A2)?
- Q3. OK to add **`config/runtime.yaml`** as a new, machine-readable config that refers to the specs (flows, role policies, model, budgets)? The specs themselves are not edited.
- Q4. Default **provider/model** in config: `anthropic` + which model ID? (Proposal: a placeholder that `validate-config` requires you to set, no silent default.)
- Q5. Phase 5 says move harness files to **`adapters/claude-code/`**, but `install.sh` + `hooks/adapter.sh` now serve six harnesses (Claude Code, Codex, Gemini CLI, Cursor, Copilot, OpenCode), and `hooks/guard.sh` is reused by the runtime. Proposal: `adapters/claude-code/` holds `install.sh`, `hooks/adapter.sh`, `templates/instructions.md`, `docs/pasang.md` and their tests (name kept as instructed, README explains it covers all harness installs); `hooks/guard.sh` and `bin/` stay because the runtime uses them. Agree, or prefer `adapters/harness/`?
- Q6. Your last message says **push** and keep the README updated through every phase. I will push `develop` after each phase (never `master`, no PR) and add a short "runtime migration status" section to the README now, rewritten fully in Phase 5. Correct?

## 8. Progress log
- Phase 0 (2026-12-01): audit, glossary, context map, this plan. Approved by the user ("lanjut, uji dengan hati-hati"); open questions Q1–Q6 taken as the proposals written above.
- Phase 1 (2026-12-01): domain model, pure. `src/agent/{shared,execution,governance,workflow}/domain`. 117 unit tests (`tests_py/unit`) with network, filesystem and subprocess blocked by an autouse fixture; pass on Python 3.11.18 and 3.13. ruff, mypy --strict and 5 import-linter contracts pass; each contract was shown to fail on a deliberate violation. Added events `RunPaused`/`RunResumed` (execution) and `TicketMoved` (workflow) — see glossary.
- Phase 2 (2026-12-01): application layer. Execution: ports, conversation builder (untrusted wrapping, context trimming recorded in the Step), agent loop, ResumeRun. Governance: AuthorizeToolCall, RequestGate/ApproveGate/RejectGate/GateQuery. Workflow: ports, RuntimeConfig, prompts, ValidateConfig, RunEpic/RunTicket (flow gates, model gates, retry limit -> escalation gate, interrupted runs resume). 161 tests. Mutation checks: 5 loop mutations and 9 orchestrator mutations each made a test fail. Fixed a wrong Phase 1 invariant (same-role handoff). Every commit on `develop` was re-run in a clean worktree and passes. Lesson: `addopts=-q` plus `-q` hid the pytest summary; removed.
- Phase 3 (2026-12-01): infrastructure. Append-only file repositories per context (runs, gates, epics) with a reflection codec; partial last line skipped on resume. Tools with JSON-schema validation, symlink-resolved paths, redaction, truncation, dry-run previews; run_command without shell, minimal env, guard.sh as 2nd layer. Local ticket/docs platforms. `config/runtime.yaml` + spec loader: real specs load as 12 roles, 11 skills, 21 named steps, 5 flows, 0 validation problems. AnthropicModelAdapter (claude-api skill consulted: thinking cannot be disabled on the configured model, forced tool_choice 400s, replaying thinking after history edits 400s -> adapter never replays thinking; prompt caching; refusal fallback; transient-only retries) and a stateless FakeModelAdapter. 205 tests.
- Phase 4 (2026-12-01): CLI (`run`, `resume`, `approve`, `reject`, `status`, `logs`, `eval`, `validate-config`; dry-run default), composition root, JSON-lines observability from the event log, 7 evals through the real runtime with a scripted model (disabling the policy makes 2 of them fail, as it should), glossary and independence tests, CI (3.11 + 3.13). Simulated CI in a clean Python 3.11 venv: every gate passes (225 tests, 7/7 evals, validate-config OK). Found and fixed: `python -m importlinter.cli lint` passed silently -> `lint-imports`; the composition root imports the adapter, so the SDK contract checks direct imports. Honest note: commits 7c08c4f and 565caf6 fail `ruff check` (one over-long docstring line, fixed in 08c93a2); history is not rewritten. Every other commit passes all gates (verified in a clean worktree).

- Phase 5 (2026-12-01): docs. `docs/runtime.md` (architecture, run, extend, permission model, gate flow), `docs/known-gaps.md` (the four non-goals plus what is not implemented yet), `CHANGELOG.md`, README rewritten (dependency statement, quick start with the scripted model, verified by running it in a scratch workspace). Harness files moved to `adapters/claude-code/` as proposed in Q5 (`install.sh`, `hooks/adapter.sh`, `templates/instructions.md`, launchd plist, their tests; `docs/pasang.md` became its README); `hooks/guard.sh` and `bin/` stay because the runtime uses them. Honest note: the pure renames staged with `git mv` slipped into `8c4362c`, so `8c4362c` and `d393a5b` fail one bash assertion (`readme_test`: link `docs/pasang.md`); `76f80e3` fixes it. History is not rewritten.
