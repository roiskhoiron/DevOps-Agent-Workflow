"""Acceptance criteria 5 and 6: no Claude Code or agent framework in src/, provider SDK only in one place."""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "agent"
FRAMEWORKS = {
    "claude_agent_sdk",
    "claude_code",
    "langchain",
    "langchain_core",
    "langgraph",
    "crewai",
    "autogen",
    "llama_index",
    "semantic_kernel",
    "agents",
    "openai_agents",
    "smolagents",
    "haystack",
    "pydantic_ai",
}


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


def test_no_agent_framework_or_claude_code_import() -> None:
    offenders = {str(p.relative_to(SRC)): sorted(imports(p) & FRAMEWORKS) for p in SRC.rglob("*.py")}
    assert not {k: v for k, v in offenders.items() if v}


def test_no_runtime_call_to_the_claude_cli() -> None:
    for p in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value.strip() not in {"claude", "claude-code"}, f"{p}: calls the claude CLI?"
                assert "~/.claude" not in node.value, f"{p}: depends on Claude Code config"


def test_provider_sdk_is_imported_by_exactly_one_module() -> None:
    users = sorted(str(p.relative_to(SRC)) for p in SRC.rglob("*.py") if "anthropic" in imports(p))
    assert users == ["integration/infrastructure/anthropic_model.py"]
