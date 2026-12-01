# Changelog

## agentic-1.0 — 2026-12-01

The workflow becomes a self-contained agentic runtime that does not depend on Claude Code or any other agent
harness. The model is reached only through `ModelPort`; the specs (`agents/`, `skills/`, `skills/_shared/`)
stay the source of truth and are loaded as configuration.

### Added
- `src/agent/`: runtime in Python 3.11+, Domain-Driven Design with four bounded contexts (workflow, execution,
  governance, integration), a minimal shared kernel and the `agent` CLI. Dependency rules enforced by five
  import-linter contracts.
- Aggregates with tested invariants: `Run` (event-sourced, owns Steps), `Epic` (owns Tickets), `Gate`.
- Hand-written agent loop with stop reasons (`completed`, `max_steps`, `token_budget`, `gate_pending`,
  `policy_denied`, `fatal_error`), resume from the event log, context trimming recorded per step.
- Deny-by-default `PermissionPolicy` per role: tools, read/write path scopes, command allowlist,
  write-requires-approval; `.git`/`.agent` never writable; agents never move a ticket to Done.
- Orchestration of epics → tickets → role dispatch along the skill flows, with flow gates, model-requested
  gates, approvals, rejections, a retry limit and escalation.
- `config/runtime.yaml`: model, budgets, step order of the five flows, role policies citing the specs.
- Adapters: Anthropic Messages API (timeouts, transient-only retries, prompt caching, refusal fallback),
  scripted fake model, tools (`read_file`, `list_dir`, `search_text`, `write_file`, `run_command`,
  `ticket_read`, `ticket_update`) with JSON-schema validation, truncation, redaction and dry-run, local
  ticket and docs platforms, append-only file repositories under `.agent/`.
- `hooks/guard.sh` reused as a second safety layer for `run_command`.
- CLI: `run`, `resume`, `approve`, `reject`, `status`, `logs`, `eval`, `validate-config`; dry-run by default.
- Observability: JSON lines per step (run, role, tools, summaries, duration, tokens, cost) and run summaries,
  derived from the event log.
- Evals per role with the scripted model; CI for ruff, mypy, import-linter, tests, evals, validate-config.
- Docs: `docs/runtime.md`, `docs/known-gaps.md`, `docs/glossary.md`, `docs/context-map.md`,
  `docs/agentic-migration-plan.md`.

### Changed
- Harness-specific files moved to `adapters/claude-code/` (optional): `install.sh`, `hooks/adapter.sh`,
  `templates/instructions.md`, the launchd plist and their tests; `docs/pasang.md` became its README.
- Spec references point to the tool-neutral path `~/.agent-workflow/devops` instead of `~/.claude`.

### Known gaps
See [docs/known-gaps.md](docs/known-gaps.md): no evals against a live model, no model routing, no vector
retrieval, no parallel agents, local ticket/docs platforms only.
