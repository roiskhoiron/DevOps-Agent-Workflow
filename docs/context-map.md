# Context map

Four bounded contexts. Terms per context: [glossary.md](glossary.md).

```mermaid
flowchart LR
  subgraph core[workflow - core domain]
    W[Epic, Ticket, Role, SkillFlow, Skill, Handoff]
  end
  subgraph sup1[execution - supporting]
    E[Run, Step, ToolCall, Budget, StopReason]
  end
  subgraph sup2[governance - supporting]
    G[PermissionPolicy, Gate, Approval]
  end
  subgraph gen[integration - generic]
    I[ModelPort, ToolPort, TicketPlatformPort, DocsPlatformPort adapters]
  end
  K[(shared kernel: ids, DomainEvent, Clock)]

  W -- "customer/supplier: RunTicket starts a Run for a Role" --> E
  E -- "events: StepCompleted, RunCompleted, RunFailed" --> W
  E -- "asks before every ToolCall: AuthorizeToolCall" --> G
  G -- "GateRequested / GateApproved / GateRejected" --> W
  G -- "GateRequested stops the Run (GATE_PENDING)" --> E
  E -- "ports, ACL" --> I
  W -- "ports, ACL: ticket + docs platform" --> I
  W & E & G -.-> K
```

## Relationships

| Upstream → downstream | Pattern | What crosses the boundary |
|---|---|---|
| workflow → execution | Customer/supplier. workflow is the customer: it decides *which* Role runs *which* Skill with *which* context; execution supplies the loop | `StartRun` command (role name, system prompt, task text, allowed tools, budget). Returns a `RunId` |
| execution → workflow | Published events | `RunCompleted` (with the Handoff text), `RunFailed`, `GateRequested`. workflow turns them into Ticket state and the next FlowStep |
| execution → governance | Conformist: execution obeys whatever governance decides | `AuthorizeToolCall(role, tool_call)` → `Allowed` / `Denied(reason)` / `NeedsApproval(gate)` |
| governance → workflow | Published events | `GateRequested`, `GateApproved`, `GateRejected`. A Ticket cannot be Done while a Gate is pending |
| execution, workflow → integration | Anti-corruption layer. Ports are defined in the *application* layer of the consuming context; adapters in `integration/infrastructure` translate provider types to port types | `ModelPort`, `ToolPort`, `TicketPlatformPort`, `DocsPlatformPort`, repositories, `Clock` |
| all → shared kernel | Shared kernel, kept minimal | `DomainEvent` base, id value objects (`RunId`, `TicketId`), `Clock` protocol |

## Rules that keep the map honest
- No context imports another context's `domain` package. Cross-context calls go through `application` use cases or events. Enforced by import-linter contracts in `pyproject.toml` (Phase 1).
- `integration` holds no business rules. It never decides whether a call is allowed; governance does.
- Provider SDK types (e.g. Anthropic message classes) exist only in `integration/infrastructure`.
- The specs (`skills/`, `agents/`, `skills/_shared/`) are read by `workflow/infrastructure` config loaders; no other context reads spec files.
