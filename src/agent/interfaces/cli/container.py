"""Composition root: the only place that picks concrete adapters. Swapping the model provider means a
config change plus one adapter class registered in `MODEL_PROVIDERS`."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from agent.execution.application.loop import AgentLoop, LoopSettings
from agent.execution.application.ports import ModelPort
from agent.execution.infrastructure.run_repository import FileRunRepository
from agent.governance.application.authorize import (
    MODEL_REQUESTABLE_GATES,
    AuthorizeToolCall,
    command_matcher,
)
from agent.governance.application.gates import ApproveGate, GateQuery, RejectGate, RequestGate
from agent.governance.infrastructure.gate_repository import FileGateRepository
from agent.integration.infrastructure.local_platforms import LocalDocsPlatform, LocalTicketPlatform
from agent.integration.infrastructure.redaction import Redactor, secret_values
from agent.integration.infrastructure.system import SystemClock, new_id
from agent.integration.infrastructure.tools import (
    ListDir,
    ReadFile,
    RunCommand,
    SearchText,
    TicketRead,
    TicketUpdate,
    ToolRegistry,
    Workspace,
    WriteFile,
)
from agent.shared.clock import Clock
from agent.workflow.application.config import RuntimeConfig
from agent.workflow.application.orchestration import RunEpic
from agent.workflow.infrastructure.epic_repository import FileEpicRepository
from agent.workflow.infrastructure.spec_loader import LoadedConfig

DEFAULT_CONFIG = Path(__file__).resolve().parents[4] / "config" / "runtime.yaml"


def _fake_model(config: RuntimeConfig) -> ModelPort:
    from agent.integration.infrastructure.fake_model import FakeModelAdapter

    if not config.model.scenario:
        raise SystemExit("provider fake butuh --scenario <file.yaml>")
    return FakeModelAdapter.from_file(Path(config.model.scenario))


def _anthropic_model(config: RuntimeConfig) -> ModelPort:
    from agent.integration.infrastructure.anthropic_model import AnthropicModelAdapter, AnthropicSettings

    m = config.model
    settings = AnthropicSettings(m.model, m.timeout_seconds, m.max_retries, m.effort, m.refusal_fallback)
    return AnthropicModelAdapter(settings, network_allowlist=config.network_allowlist)


# The only place that knows which model providers exist. A new provider = one adapter in
# integration/infrastructure + one entry here; `model.provider` in config then selects it.
MODEL_PROVIDERS: dict[str, Callable[[RuntimeConfig], ModelPort]] = {
    "anthropic": _anthropic_model,
    "fake": _fake_model,
}


def build_model(config: RuntimeConfig, spec_root: Path) -> ModelPort:
    factory = MODEL_PROVIDERS.get(config.model.provider)
    if factory is None:
        raise SystemExit(f"provider tidak didukung: {config.model.provider}")
    return factory(config)


@dataclass
class Container:
    loaded: LoadedConfig
    workspace: Path
    dry_run: bool
    model_factory: Callable[[RuntimeConfig, Path], ModelPort] = build_model
    clock: Clock = field(default_factory=SystemClock)

    def __post_init__(self) -> None:
        cfg = self.loaded.config
        self.ws = Workspace.at(self.workspace, self.loaded.spec_root)
        state = self.ws.state_dir
        self.redact = Redactor(secret_values(dict(os.environ)))
        self.tickets = LocalTicketPlatform(self.ws.root, state)
        self.docs = LocalDocsPlatform(self.ws.root, state, dry_run=self.dry_run)
        self.tools = ToolRegistry(
            [
                ReadFile(self.ws),
                ListDir(self.ws),
                SearchText(self.ws),
                WriteFile(self.ws),
                RunCommand(self.ws, self.loaded.guard, command_matcher(cfg.dry_run_safe_commands)),
                TicketRead(self.tickets),
                TicketUpdate(self.tickets),
            ],
            self.redact,
        )
        self.runs = FileRunRepository(state)
        self.gates = FileGateRepository(state)
        self.epics = FileEpicRepository(state)
        self.gate_query = GateQuery(self.gates)
        self.gate_request = RequestGate(self.gates, self.clock, lambda: new_id("gate"), cfg.approvers)
        self.approve = ApproveGate(self.gates, self.clock)
        self.reject = RejectGate(self.gates, self.clock)
        self._model: ModelPort | None = None

    @property
    def model(self) -> ModelPort:
        if self._model is None:  # built lazily: status/logs/approve need no model or API key
            self._model = self.model_factory(self.loaded.config, self.loaded.spec_root)
        return self._model

    def run_epic(self) -> RunEpic:
        cfg = self.loaded.config
        loop = AgentLoop(
            self.model,
            self.tools,
            AuthorizeToolCall(cfg.policies),
            self.gate_request,
            self.runs,
            self.clock,
            LoopSettings(
                max_output_tokens=cfg.model.max_output_tokens,
                max_context_tokens=cfg.model.max_context_tokens,
                max_denials=cfg.budgets.max_denials,
                dry_run=self.dry_run,
                gate_kinds=MODEL_REQUESTABLE_GATES,
            ),
        )
        return RunEpic(
            cfg,
            self.epics,
            self.tickets,
            self.docs,
            loop,
            self.gate_query,
            self.gate_request,
            self.clock,
            new_id,
        )

    def epic_waiting_on(self, gate_id: str) -> str | None:
        for epic_id in self.epics.list_ids():
            if any(gate_id in t.pending_gates for t in self.epics.load(epic_id).tickets):
                return str(epic_id)
        return None
