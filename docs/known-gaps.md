# Known gaps (agentic-1.0)

What 1.0 does **not** do, and why. Each item says what exists today instead.

## Out of scope for 1.0 (by decision)
| Gap | Why | Today | Next step |
|---|---|---|---|
| **Evals against a live model** | non-goal; costs money and is non-deterministic | evals use the scripted `FakeModelAdapter`; they test the harness (policy, gates, resume, handoffs), not model judgment. The Anthropic adapter is unit-tested with a stub client only and **has not been called against the real API** | a small paid eval set per role, run on demand, scored against the same expectations |
| **Model routing** | non-goal | one model for every role (`model.model`); the `model:` frontmatter in `agents/*.md` (opus/sonnet/haiku/fable) is ignored | per-role model in config, chosen by the composition root |
| **Vector retrieval** | non-goal | roles find context with `read_file`, `list_dir`, `search_text` | an index over `docs/` and the repo |
| **Parallel agents** | non-goal | the specs' team mode (teammates, Orca panels) runs as sequential role dispatch, one step at a time; tickets in a batch are interleaved, not concurrent | parallel tickets with per-staging locks |

## Not implemented yet
| Gap | Impact | Workaround |
|---|---|---|
| **Real ticket platforms** (Jira, GitHub Projects, GitLab board) | only the local/manual platform (`docs/tickets/<KODE>/tiket.md` + `.agent/tickets/`); the specs' first-run question ("Tiket dikelola di mana?") is not asked by the runtime | use the harness adapter (`adapters/claude-code/`) for real platforms, or write an adapter for `TicketPlatformPort` |
| **Other docs platforms** (Claude Docs, Confluence) | only `docs/` in the workspace | same: an adapter for `DocsPlatformPort` |
| **Project memory** | the specs keep answers (branches, inventories, Vault, owner) in "memory project"; the runtime has no memory store, so roles may ask again | write them in the infra repo's `CLAUDE.md`/`AGENTS.md` `## Catatan agen`, which roles read with `read_file` |
| **Planner, HoE, PjM, Eskalasi in flows** | defined and policy-checked, but no flow step uses them (team mode of `validate-tiket` / `develop-tiket`) | add steps in `config/runtime.yaml` |
| **Hidden reasoning across turns** | the Anthropic adapter never replays thinking blocks, because context trimming edits earlier turns and the configured model rejects replayed thinking after such edits (400). The model re-reads its visible text and tool results each turn, not its previous hidden reasoning | server-side tool-result clearing or compaction instead of local trimming |
| **Context trimming is approximate** | token use is estimated at 4 characters per token | use the provider's token counting |
| **Network isolation of commands** | `run_command` cannot restrict the network of the processes it starts; only the model API host is allowlisted | run the runtime in a container/sandbox with egress rules; `guard.sh` still blocks pipelines and production inventory |
| **guard.sh coverage** | written for harness hooks: does not see `ssh`, wrapper scripts, or writes done by allowed commands (e.g. a script that edits files) | keep command allowlists narrow; never give the runtime production SSH keys |
| **Staging locks** | the policy allows `$AGENT_WORKFLOW_DIR/bin/lock.sh`, and guard.sh requires the runtime process to hold the lock, but nothing forces a role to take it before applying | a dedicated `staging_lock` tool, or the orchestrator taking the lock around `apply-staging` |
| **Re-executed steps** | if the process dies after a tool ran but before its Step was recorded, the tool runs again on resume (writes are idempotent; commands may not be) | record a "tool started" event before execution |
| **Platforms** | tested on Linux only (local, plus GitHub Actions ubuntu with Python 3.11 and 3.13); `run_command` needs `bash` and `jq` for `guard.sh`. macOS is untested, Windows is not supported | run on Linux, or in WSL/a container |
| **Audit flow ticket** | `audit-issue` needs a ticket id; create a local `docs/tickets/AUDIT-<n>/tiket.md` with the complaint | a free-text entry point |
| **Commit hygiene** | commits `7c08c4f` and `565caf6` on `develop` fail `ruff check` (one long docstring line, fixed in `08c93a2`); commits `8c4362c` and `d393a5b` fail one bash assertion (README still linked `docs/pasang.md`, whose rename slipped into `8c4362c`; fixed in `76f80e3`). History is not rewritten | none needed; every other commit passes all gates |
