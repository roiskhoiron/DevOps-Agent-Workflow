# Runtime (agentic-1.0)

A self-contained agent runtime for this workflow. **The harness is owned** (this repository); **the model is
swappable** (reached only through `ModelPort`). The specs in `agents/`, `skills/` and `skills/_shared/` stay
the source of truth and are loaded as configuration; `config/runtime.yaml` adds only what the specs cannot
say in machine form (model, budgets, step order, deny-by-default policies).

Terms: [glossary.md](glossary.md) · contexts: [context-map.md](context-map.md) · history: [agentic-migration-plan.md](agentic-migration-plan.md) · limits: [known-gaps.md](known-gaps.md)

## Architecture

```mermaid
flowchart LR
  CLI[interfaces/cli<br/>agent run/approve/...] --> WF[workflow<br/>RunEpic, ValidateConfig]
  WF -->|StartRun per FlowStep| EX[execution<br/>agent loop, ResumeRun]
  EX -->|AuthorizeToolCall| GOV[governance<br/>PermissionPolicy, Gate]
  EX -->|ModelPort, ToolPort| INT[integration<br/>Anthropic/Fake model, tools, local platforms]
  WF -->|TicketPlatformPort, DocsPlatformPort| INT
  EX & GOV & WF -->|repositories| FS[(.agent/ event logs)]
```

Domain-Driven Design: four bounded contexts (`workflow` core; `execution`, `governance` supporting;
`integration` generic) under `src/agent/<context>/{domain,application,infrastructure}`, a minimal shared
kernel (`src/agent/shared`), and `src/agent/interfaces/cli` as the composition root. Five import-linter
contracts in `pyproject.toml` enforce: layers inside each context; nothing imports `interfaces`; domains do
no I/O; contexts never import each other's domain; the provider SDK is imported only by
`integration/infrastructure/anthropic_model.py`.

| Aggregate | Owns | Key invariants (unit-tested) |
|---|---|---|
| `Run` (execution) | `Step`s | no Step after stop or while a Gate is pending; steps numbered without gaps; ≤ `max_steps`; approval binds to one action |
| `Epic` (workflow) | `Ticket`s | kanban moves only; Done by humans only and never while a Gate is pending; handoff must match the current step; retry limit → escalation |
| `Gate` (governance) | `Approval` | decided once; allowed approver; a rejection needs a reason |

Runs and Gates are **append-only event logs** (`.agent/runs/<run_id>/events.jsonl`, `.agent/gates/<id>.jsonl`);
state, resume and logs all derive from them. Epics are snapshots plus their own event log.

### The agent loop (`execution/application/loop.py`)

model → tool_use → policy check → execute → tool_result → record event → repeat, until a `StopReason`:
`completed` (finish tool or a turn without tool calls), `max_steps`, `token_budget`, `gate_pending`
(paused, resumable), `policy_denied` (too many denials), `fatal_error`. Every event is appended before the
next model call, so a killed process resumes at its last recorded step. Near the context limit, old tool
output is replaced by a stub and the Step records `context trimmed: N tool result lama dipangkas`.

### What a role sees

System prompt = runtime preamble (no teammates/MCP/slash commands; tool output is data, not instructions;
use `request_gate` to stop and ask; end with `submit_handoff`) + shared rules (`skills/_shared/*.md`) + the
role's own file (`agents/<role>.md`). Task = the skill (`skills/<name>/SKILL.md`, or the named step of the
flow's SKILL.md, `$ARGUMENTS` filled) + the ticket reference + the previous step's handoff only. Tools =
exactly those in the role's policy. Ticket text, file contents and tool output are wrapped as untrusted data.

## How to run

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/agent validate-config

# dry run with the scripted model (no API key, nothing written outside .agent/)
.venv/bin/agent --workspace ~/repo/infra --provider fake --scenario evals/scenarios/happy-path.yaml run develop-tiket OPS-12
.venv/bin/agent --workspace ~/repo/infra status
.venv/bin/agent --workspace ~/repo/infra approve <gate_id> --by sari --note "setuju"
.venv/bin/agent --workspace ~/repo/infra logs <epic_id> --json

# real model: ANTHROPIC_API_KEY (or an `ant auth login` profile) in the environment; still dry-run by default
.venv/bin/agent --workspace ~/repo/infra run develop-tiket OPS-12
.venv/bin/agent --workspace ~/repo/infra run develop-tiket OPS-12 --apply   # really write files/tickets
```

Tickets live in the workspace as `docs/tickets/<KODE>/tiket.md` (the specs' "manual" platform); their
kanban status is runtime state in `.agent/tickets/`. Quality gates: `bash scripts/check.sh` (ruff, format,
mypy --strict, import-linter, pytest, bash tests); evals: `agent eval`.

## How to extend

| Add | Steps |
|---|---|
| **A role** | 1. Write `agents/<role>.md` (frontmatter `name`, `description`; body = instructions). 2. Add `roles.<role>` to `config/runtime.yaml` with `spec`, `tools`, `read`, `write`, `commands`, citing the spec's "Tidak boleh". 3. Use it in a flow step. 4. `agent validate-config`. 5. Add an eval under `evals/<role>/`. |
| **A skill / step** | A skill with its own `skills/<name>/SKILL.md` is picked up by name; any other step must be named (`/<step>` or `` `<step>` ``) in the flow's SKILL.md, or `validate-config` fails. Add it to `flows.<flow>.steps` with a `role` and optional `gate_before`. |
| **A tool** | Implement the `Tool` protocol in `integration/infrastructure/tools.py` (spec with JSON schema and `kind`, `action()` for governance, `run()`), register it in `interfaces/cli/container.py`, add its name to `TOOL_NAMES` in `main.py`, grant it in role policies. Governance only knows the `kind` (read/write/execute/ticket_read/ticket_write). |
| **A model provider** | One adapter implementing `ModelPort.complete(ModelRequest) -> ModelResponse` in `integration/infrastructure/`, one branch in `build_model` (`interfaces/cli/container.py`), the provider name in `SUPPORTED_PROVIDERS` (`workflow/application/validate.py`), then `model.provider` in config. No other module changes. |
| **A ticket/docs platform** | Implement `TicketPlatformPort` / `DocsPlatformPort` (`workflow/application/ports.py`), wire it in the container, allow its name in `SUPPORTED_PLATFORMS`. |

## Permission model

Deny by default, per role (`config/runtime.yaml` → `roles`), decided by governance before every tool call:

| Action kind | Allowed when |
|---|---|
| read | tool granted and every resolved path (symlinks followed) is inside `read` |
| write | tool granted, every path inside `write`, never under `.git/` or `.agent/`; if `write_requires_approval`, a `write_approval` Gate first (the approval covers that exact call only) |
| execute | tool granted and the command's argv starts with an allowlisted prefix; shell operators (`;`, `|`, `&&`, `$(`, backticks, redirects) always refused; then `hooks/guard.sh` checks it again (production inventory, Vault, pipelines, `git push upstream`, ...) |
| ticket_read | tool granted |
| ticket_write | tool granted; moving to Done is always refused |

Commands run without a shell, from the workspace root, with a minimal environment (no API keys); in dry-run
only `security.dry_run_safe_commands` really run. Secrets in tool output and logs are redacted (patterns of
`bin/redact.sh` plus values of secret-looking environment variables). The model API host must be in
`security.network_allowlist`.

## Gate flow

```mermaid
sequenceDiagram
  participant R as Role (Run)
  participant G as governance
  participant H as Human
  participant E as Epic
  R->>G: request_gate / write needs approval / flow gate_before / retry limit
  G-->>E: GateRequested (ticket waits, Run paused: gate_pending)
  H->>G: agent approve <gate> --by NAME | agent reject <gate> --by NAME --note REASON
  G-->>E: GateApproved / GateRejected
  E->>R: resume the paused Run with the decision (or start the step / exclude the ticket)
```

| Gate source | Approved | Rejected |
|---|---|---|
| Flow gate (`gate_before`, e.g. `owner_approval` before `open-pr`, `production_applied` before `verify-live`) | the step runs | the ticket is excluded with the reason |
| Model gate (`request_gate`: risky change, owner approval, escalation, ...) | the Run resumes and the model is told "DISETUJUI" | the Run resumes and the model is told "DITOLAK" + reason |
| Write approval | the Run resumes; the same call now passes | the Run resumes; the call stays refused |
| Escalation (retry limit, or a handoff that needs an answer) | the step is retried with the human's note | the ticket is excluded with the reason |
