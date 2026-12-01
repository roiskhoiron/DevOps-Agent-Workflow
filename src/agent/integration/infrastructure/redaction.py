"""Secret redaction for tool output and logs (same rules as bin/redact.sh, plus known secret values).

Dropped lines become "[disensor oleh runtime]". Values of environment variables whose name looks secret
(API keys, tokens, passwords) are replaced wherever they appear, so a key never reaches a log or the model.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

PLACEHOLDER = "[disensor oleh runtime]"
_SECRET_KEY = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|private[_-]?key|access[_-]?key|credential|vault_[a-z0-9_]+)"
    r"[\"']?\s*[:=]",
    re.IGNORECASE,
)
_SECRET_ENV_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)", re.IGNORECASE)
_HEX_LINE = re.compile(r"^\s*[0-9a-fA-F]+\s*$")


def secret_values(environ: Mapping[str, str]) -> list[str]:
    """Values of env vars that look like secrets (long enough to be safe to search for)."""
    return sorted(
        {v for k, v in environ.items() if _SECRET_ENV_NAME.search(k) and len(v) >= 8}, key=len, reverse=True
    )


class Redactor:
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets = [s for s in secrets if s]

    def __call__(self, text: str) -> str:
        for s in self._secrets:
            text = text.replace(s, "[RAHASIA]")
        out: list[str] = []
        in_pem = in_vault = False
        for line in text.split("\n"):
            if in_pem:
                if re.search(r"-----END [A-Z ]*PRIVATE KEY-----", line):
                    in_pem = False
                continue
            if re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", line):
                in_pem = True
                out.append(PLACEHOLDER)
                continue
            if in_vault:
                if _HEX_LINE.match(line):
                    continue
                in_vault = False
            if "$ANSIBLE_VAULT;" in line:
                in_vault = True
                out.append(PLACEHOLDER)
                continue
            if _SECRET_KEY.search(line) or "no_log: true" in line.lower() or "censored" in line.lower():
                out.append(PLACEHOLDER)
                continue
            out.append(line)
        return "\n".join(out)
