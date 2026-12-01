"""PermissionPolicy: deny by default. Built from config/runtime.yaml, one per Role.

Mirrors the "Tidak boleh" section of each agents/<peran>.md and the "Selalu diblokir" list in
skills/_shared/rules.md, in machine-checkable form.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agent.governance.domain.values import (
    ActionKind,
    ActionRequest,
    CommandAllowlist,
    Decision,
    GateKind,
    PathScope,
    Verdict,
    normalize_relative,
)

AGENT_FORBIDDEN_TICKET_STATUSES = frozenset({"done"})  # Done = humans only (docs/alur-kerja.md)
PROTECTED_TOP_LEVEL = frozenset({".git", ".agent"})  # repository internals and the runtime's own state


def _deny(reason: str) -> Decision:
    return Decision(Verdict.DENY, reason)


@dataclass(frozen=True)
class PermissionPolicy:
    role: str
    allowed_tools: frozenset[str] = frozenset()
    read_scope: PathScope = field(default_factory=lambda: PathScope(()))
    write_scope: PathScope = field(default_factory=lambda: PathScope(()))
    commands: CommandAllowlist = field(default_factory=lambda: CommandAllowlist(()))
    write_requires_approval: bool = False

    def decide(self, request: ActionRequest, *, pre_approved: bool = False) -> Decision:
        """ALLOW only what is explicitly granted. `pre_approved`: a human already approved this write."""
        if request.tool not in self.allowed_tools:
            return _deny(f"tool {request.tool!r} tidak diizinkan untuk peran {self.role}")
        kind = request.kind
        if kind is ActionKind.READ:
            outside = [p for p in request.paths if not self.read_scope.contains(p)]
            if not request.paths or outside:
                return _deny(f"baca di luar scope peran {self.role}: {outside or 'tanpa path'}")
            return Decision(Verdict.ALLOW, "baca dalam scope")
        if kind is ActionKind.WRITE:
            outside = [p for p in request.paths if not self.write_scope.contains(p)]
            if not request.paths or outside:
                return _deny(f"tulis di luar scope peran {self.role}: {outside or 'tanpa path'}")
            protected = [
                p for p in request.paths if (normalize_relative(p) or "").split("/")[0] in PROTECTED_TOP_LEVEL
            ]
            if protected:
                return _deny(f"tulis ke {protected} dilarang: .git dan .agent bukan wilayah agen")
            if self.write_requires_approval and not pre_approved:
                return Decision(
                    Verdict.NEEDS_APPROVAL,
                    f"peran {self.role} butuh persetujuan untuk menulis",
                    GateKind.WRITE_APPROVAL,
                )
            return Decision(Verdict.ALLOW, "tulis dalam scope")
        if kind is ActionKind.EXECUTE:
            if not request.command or not self.commands.allows(request.command):
                return _deny(f"perintah tidak ada di allowlist peran {self.role}: {request.command!r}")
            return Decision(Verdict.ALLOW, "perintah di allowlist")
        if kind is ActionKind.TICKET_READ:
            return Decision(Verdict.ALLOW, "baca tiket")
        if kind is ActionKind.TICKET_WRITE:
            status = (request.ticket_status or "").strip().lower()
            if status in AGENT_FORBIDDEN_TICKET_STATUSES:
                return _deny("Done hanya dipindah manusia; agen tidak pernah memindah tiket ke Done")
            return Decision(Verdict.ALLOW, "ubah tiket")
        return _deny(f"jenis aksi tidak dikenal: {kind}")  # pragma: no cover - exhaustive enum
