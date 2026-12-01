"""Acceptance criterion 9: glossary terms match the names used in code (both directions for the domain)."""

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "agent"
GLOSSARY = (REPO / "docs" / "glossary.md").read_text(encoding="utf-8")


def defined_names(paths: list[Path]) -> set[str]:
    names: set[str] = set()
    for p in paths:
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ClassDef | ast.FunctionDef):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return names


def glossary_code_names() -> tuple[set[str], set[str]]:
    """(code names, concept-only names). A row whose meaning starts with 'Concept' has no class."""
    code, concept = set(), set()
    for line in GLOSSARY.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        names = set(re.findall(r"`([A-Z][A-Za-z]+)`", cells[0]))
        (concept if cells[-1].startswith("Concept") else code).update(names)
    return code, concept


def test_every_glossary_code_name_exists_in_src() -> None:
    code, _ = glossary_code_names()
    missing = sorted(code - defined_names(list(SRC.rglob("*.py"))))
    assert not missing, f"in glossary but not in code: {missing}"


def test_every_domain_class_is_in_the_glossary() -> None:
    code, concept = glossary_code_names()
    domain = [p for p in SRC.rglob("*.py") if "/domain/" in str(p) or "/shared/" in str(p)]
    classes = {
        n.name
        for p in domain
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
        if isinstance(n, ast.ClassDef)
    }
    missing = sorted(classes - code - concept)
    assert not missing, f"domain classes missing from docs/glossary.md: {missing}"
