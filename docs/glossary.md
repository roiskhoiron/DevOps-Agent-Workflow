# Glossary (ubiquitous language)

The specs (skills, roles, shared rules) are written in Indonesian. The runtime code is written in English.
This table is the single mapping between the two. **Every class, value object, event and use case in
`src/agent/` must use the "Code name" column exactly.** A term that is not in this table does not get a
class. `tests/` checks that each code name listed here exists in `src/agent/` (Phase 4).

Source column: where the term is defined in the specs. `TicketId`, `RunId`, `DomainEvent`, `DomainError` and `Clock` live in the shared kernel (`src/agent/shared/`) because more than one context uses them.

## workflow (core domain)

| Code name | Spec term (source) | Meaning |
|---|---|---|
| `Epic` | batch of tickets: `--batch` (`skills/develop-tiket/SKILL.md`), "satu batch" | A group of tickets run together under one plan. The specs call it a *batch*; "Epic" is the runtime name for the aggregate that owns them. A single-ticket run is an Epic of one |
| `Ticket` | tiket, `KODE` (`skills/_shared/ticket-platform.md`) | One unit of work on the kanban board, identified by `TicketId` |
| `TicketId` | KODE = `<PREFIX>-<nomor>` (`ticket-platform.md` → KODE tiket) | Value object; e.g. `OPS-12`, `INFRA-12` |
| `TicketStatus` | Todo, In Progress, Ready To Review, Done (`docs/alur-kerja.md` → Papan kanban) | `TODO`, `IN_PROGRESS`, `READY_TO_REVIEW`, `DONE`. Agents never set `DONE` |
| `Role` | peran / agen (`agents/*.md`, `rules.md` → Tim dan model) | SPV, Planner, Validator, HoE, PjM, Eskalasi, Coder, Reviewer, QA, Release, Auditor, Analis |
| `RoleName` | `name:` in `agents/<peran>.md` | Value object; one of the twelve role file names |
| `SkillFlow` | skill flow (`docs/alur-kerja.md` → Empat skill flow) | One of the five commands: `validate-tiket`, `develop-tiket`, `rilis-tiket`, `branch-manager`, `audit-issue`. An ordered list of `FlowStep`s |
| `FlowStep` | langkah (numbered steps in each `SKILL.md` → "Langkah (skill set berurutan)") | One position in a SkillFlow: which Skill, which Role runs it, which Gate (if any) precedes it |
| `Skill` | skill set (`docs/alur-kerja.md`; `skills/<nama>/SKILL.md`) | A named procedure, e.g. `write-runbook`. Eleven have their own SKILL.md; the shared ones are named steps inside a flow's SKILL.md |
| `Handoff` | laporan / hasil ke SPV / "Lapor ke SPV: path …" (every `agents/*.md` → Tugas, last item) | The artifact one Role passes to the next: inputs, outputs (file paths), status, next role |
| `HandoffStatus` | Siap / Butuh jawaban / Tidak bisa (`agents/planner.md`); Lulus / Gagal / Tertahan (`report-format.md`) | `READY`, `NEEDS_ANSWER`, `BLOCKED`, `FAILED` |
| `Runbook` | runbook (`skills/_shared/docs-platform.md` → Runbook) | Concept (no class in 1.0): a document under `docs/runbooks/`; travels as a Handoff output path |
| `HostMap` | Peta host (`skills/develop-tiket/SKILL.md` step 3) | Concept (no class in 1.0): group → staging hosts → production host count; a Handoff output of `setup-worktree` |
| `TicketReference` | Acuan tiket (`develop-tiket` step 2) | Concept (no class in 1.0): links + refs of the documents a ticket is based on; a Handoff output |
| `Rejection` | Yang ditolak (`develop-tiket` step 2, `validate-tiket` step 3) | Concept (no class in 1.0): a reviewer point that must become a task or test case; reaches the next run through the retry note / handoff |
| `EpicId` | — (runtime only) | Value object; slug naming one batch |
| `Actor` | "manusia saja" vs agen (`docs/alur-kerja.md` → Pindah oleh) | `AGENT` or `HUMAN`; only `HUMAN` moves a ticket to Done |
| `RetryLimit` | "lewat 2 putaran" (`develop-tiket` step 7) | Failed rounds allowed at one step before escalating to a Gate (default 2) |
| `ValidationDecision` | Layak / Layak dengan catatan / Tidak layak (`validate-tiket` → Aturan keputusan) | `FEASIBLE`, `FEASIBLE_WITH_NOTES`, `NOT_FEASIBLE` |

## execution (supporting)

| Code name | Spec term (source) | Meaning |
|---|---|---|
| `Run` | one invocation of a flow by one role ("sesi", "putaran") | Aggregate root. Owns Steps. Persisted as an append-only event log |
| `RunId` | — (runtime only) | Value object |
| `Step` | — (runtime only) | One model turn plus the tool calls it made |
| `ToolCall` | perintah / alat (`skills/_shared/infra.md` → Alat uji) | Value object: tool name + JSON input |
| `ToolResult` | keluaran (`infra.md` → Log run) | Value object: output text (possibly truncated), error flag |
| `TokenBudget` | — (runtime only) | Value object: max input/output tokens for a Run |
| `StopReason` | — (runtime only) | `COMPLETED`, `MAX_STEPS`, `TOKEN_BUDGET`, `GATE_PENDING`, `POLICY_DENIED`, `FATAL_ERROR` |
| `TokenUsage` | — (runtime only) | Value object: input and output tokens spent |
| `RunStatus` | — (runtime only) | `RUNNING`, `PAUSED` (waiting on a Gate), `STOPPED` |

## governance (supporting)

| Code name | Spec term (source) | Meaning |
|---|---|---|
| `PermissionPolicy` | "Tidak boleh" section of each `agents/*.md`; "Selalu diblokir" (`rules.md`) | Deny by default; per Role: allowed tools, `PathScope`, command allowlist, write-requires-approval |
| `ActionRequest` / `ActionKind` | — (runtime only) | What a tool call would do, in governance terms: `READ`, `WRITE`, `EXECUTE`, `TICKET_READ`, `TICKET_WRITE` (+ paths, command, target ticket status) |
| `Decision` / `Verdict` | — (runtime only) | Result of `PermissionPolicy.decide`: `ALLOW`, `DENY`, or `NEEDS_APPROVAL` (with a `GateKind`) |
| `CommandAllowlist` | allowlist perintah (`rules.md` → Selalu diblokir: "panggil `ansible-playbook` langsung") | argv prefixes a Role may run; shell operators are always refused |
| `PathScope` | batas file (`rules.md` → Orkestrasi: "batas file"); worktree tiket | Value object: directories a Role may read/write |
| `Gate` | "Selalu berhenti dan tanya" (`rules.md`); gerbang validasi (`develop-tiket` step 2) | A pause that only a human can resolve. Has a `GateKind` |
| `GateKind` | see the list in `docs/agentic-migration-plan.md` → Gates | `VALIDATION`, `RISKY_CHANGE`, `OWNER_APPROVAL`, `MERGE_APPROVAL`, `RETURN_TO_TODO`, `RELEASE_CONFIRMATION`, `PRODUCTION_APPLIED`, `ESCALATION`, `WRITE_APPROVAL` |
| `GateStatus` | — (runtime only) | `PENDING`, `APPROVED`, `REJECTED`; a Gate is decided once |
| `Approval` | persetujuan pemilik DevOps (`skills/request-approval/SKILL.md`); "ya" dari user | The human decision on a Gate: approved or rejected, by whom, when, with a note |
| `Approver` | pemilik DevOps (`rules.md` → Lokasi, memory key "Pemilik DevOps") | Concept (no class in 1.0): the person named in an Approval; allowed approvers per GateKind come from `approvers:` in `config/runtime.yaml` |

## integration (generic)

| Code name | Spec term (source) | Meaning |
|---|---|---|
| `ModelPort` | — (the model behind an API) | Send messages + tool definitions, get text and tool-use requests back |
| `ToolPort` | alat (`docs/alat.md`) | Execute one ToolCall |
| `TicketPlatformPort` | platform tiket (`ticket-platform.md`): operations *baca tiket*, *cari tiket*, *komentar tiket*, *geser status* | `read_ticket`, `search_tickets`, `comment_ticket`, `move_ticket` |
| `DocsPlatformPort` | platform dokumentasi (`docs-platform.md`) | `publish_report`, `read_document` |
| `RunRepository`, `EpicRepository` | — | Persistence ports |
| `Clock` | — | Time source, so domain and tests stay deterministic |

## Shared kernel

| Code name | Spec term (source) | Meaning |
|---|---|---|
| `DomainEvent` | — (runtime only) | Base class of every event below; carries `occurred_at` from the Clock |
| `DomainError` | — (runtime only) | Raised when an operation would break an invariant of an aggregate or value object |

## Domain events

| Event | Raised when |
|---|---|
| `RunStarted` | a Run begins |
| `StepCompleted` | a Step finished (model turn + tool results recorded) |
| `RunPaused` / `RunResumed` | the Run starts / stops waiting on a Gate. These are execution's own events, so the execution context never imports governance events |
| `GateRequested` | a Gate opens (the Run stops with `GATE_PENDING`) |
| `GateApproved` / `GateRejected` | a human resolves a Gate |
| `HandoffProduced` | a Role finishes and hands its artifact to the next Role |
| `TicketMoved` | a Ticket changes kanban column (who moved it is recorded) |
| `RunCompleted` / `RunFailed` | a Run stops |
