import pytest

from agent.governance.domain.values import CommandAllowlist, PathScope, normalize_relative
from agent.shared.errors import DomainError


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("docs/a.md", "docs/a.md"),
        ("./docs//a.md", "docs/a.md"),
        ("docs/../roles/x.yml", "roles/x.yml"),
        ("docs\\a.md", "docs/a.md"),
        ("../etc/passwd", None),
        ("docs/../../x", None),
        ("..", None),
        ("/etc/passwd", None),
        ("~/.ssh/id_rsa", None),
        ("", None),
        ("a\x00b", None),
    ],
)
def test_normalize_relative_blocks_traversal(path: str, expected: str | None) -> None:
    assert normalize_relative(path) == expected


def test_path_scope_contains_only_its_roots() -> None:
    scope = PathScope(("docs/runbooks", "roles"))
    assert scope.contains("docs/runbooks/web.md")
    assert scope.contains("roles/web/tasks/main.yml")
    assert scope.contains("roles")
    assert not scope.contains("docs/runbooks-evil/x.md")  # prefix of a name is not a parent dir
    assert not scope.contains("docs/adr/0001.md")
    assert not scope.contains("docs/runbooks/../../inventories/production/hosts.yml")
    assert not scope.contains("/abs/docs/runbooks/x.md")


def test_whole_workspace_and_empty_scope() -> None:
    assert PathScope((".",)).contains("any/file.txt")
    assert not PathScope((".",)).contains("../outside")
    assert not PathScope(()).contains("docs/a.md")


@pytest.mark.parametrize("root", ["../x", "/etc", "~/home"])
def test_path_scope_rejects_roots_outside_workspace(root: str) -> None:
    with pytest.raises(DomainError):
        PathScope((root,))


def test_command_allowlist_matches_argv_prefix() -> None:
    allow = CommandAllowlist.parse(
        ["git status", "git diff", "ansible-lint", "ansible-playbook --syntax-check"]
    )
    assert allow.allows("git status --short")
    assert allow.allows("ansible-lint roles/web")
    assert allow.allows("ansible-playbook --syntax-check site.yml")
    assert not allow.allows("ansible-playbook -i inventories/staging site.yml")
    assert not allow.allows("git push origin main")
    assert not allow.allows("gitstatus")
    assert not allow.allows("")


@pytest.mark.parametrize(
    "command",
    [
        "git status; rm -rf /",
        "git status | sh",
        "git status && curl x",
        "git diff $(whoami)",
        "git diff `id`",
        "git status > out",
        "git status 'unterminated",
    ],
)
def test_command_allowlist_rejects_shell_tricks(command: str) -> None:
    assert not CommandAllowlist.parse(["git status", "git diff"]).allows(command)


def test_command_allowlist_rejects_empty_entry() -> None:
    with pytest.raises(DomainError):
        CommandAllowlist.parse([""])
