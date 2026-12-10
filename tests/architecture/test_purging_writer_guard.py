"""Only the account purge may put a user into ``PURGING`` (FR-088; T228).

``PURGING`` opens deletes that the audit and policy-version triggers refuse otherwise
(migrations 0001, 0002, 0005). So no code in ``src/`` may write that status except the purge
itself, the US12 ``PurgeParent`` use case (tasks.md T228). This scan fails on:

- ``AccountStatus.PURGING`` (any ``.PURGING`` attribute) used anywhere but a comparison;
- the string ``"PURGING"`` used anywhere but a comparison, a type annotation (``Literal[...]``)
  or the enum's own definition;
- SQL text that writes it (``UPDATE`` or ``INSERT`` mentioning ``PURGING``).

Reading the status (``user.status is AccountStatus.PURGING``) stays allowed everywhere.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
ALLOWED = frozenset({"src/ogk/modules/identity/application/purge_parent.py"})  # T228
SQL_WRITE = re.compile(r"\b(UPDATE|INSERT)\b", re.IGNORECASE)


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _inside(node: ast.AST, parents: dict[ast.AST, ast.AST], kinds: tuple[type, ...]) -> bool:
    while node in parents:
        node = parents[node]
        if isinstance(node, kinds):
            return True
    return False


def _in_annotation(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    while node in parents:
        parent = parents[node]
        if isinstance(parent, ast.AnnAssign) and node is parent.annotation:
            return True
        if isinstance(parent, ast.arg | ast.FunctionDef) and node is getattr(
            parent, "annotation", getattr(parent, "returns", None)
        ):
            return True
        node = parent
    return False


def _enum_definition(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """``PURGING = "PURGING"`` in a class body (the enum member itself)."""
    parent = parents.get(node)
    return (
        isinstance(parent, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "PURGING" for t in parent.targets)
        and isinstance(parents.get(parent), ast.ClassDef)
    )


def purging_writes(source: str, where: str) -> list[str]:
    """``where:line`` of each place in ``source`` that may write the PURGING status."""
    tree = ast.parse(source)
    parents = _parents(tree)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "PURGING":
            if not _inside(node, parents, (ast.Compare,)):
                found.append(f"{where}:{node.lineno}: AccountStatus.PURGING outside a comparison")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            if "PURGING" not in text:
                continue
            if SQL_WRITE.search(text):
                found.append(f"{where}:{node.lineno}: SQL writing PURGING")
            elif text == "PURGING" and not (
                _inside(node, parents, (ast.Compare,))
                or _in_annotation(node, parents)
                or _enum_definition(node, parents)
            ):
                found.append(f"{where}:{node.lineno}: 'PURGING' outside a comparison")
    return found


def test_no_code_outside_the_account_purge_writes_purging() -> None:
    found = []
    for path in sorted(SRC.rglob("*.py")):
        where = path.relative_to(ROOT).as_posix()
        if where not in ALLOWED:
            found += purging_writes(path.read_text(encoding="utf-8"), where)
    assert found == []


@pytest.mark.parametrize(
    "source",
    [
        "user = replace(user, status=AccountStatus.PURGING)\n",
        "row.status = AccountStatus.PURGING\n",
        "row.status = 'PURGING'\n",
        "stmt = update(UserRow).values(status='PURGING')\n",
        "AccountStatus('PURGING')\n",
        "db.execute(\"UPDATE users SET status = 'PURGING' WHERE id = ?\")\n",
        'db.execute("""INSERT INTO users (status)\n VALUES (\'PURGING\')""")\n',
    ],
)
def test_the_guard_catches_each_kind_of_write(source: str) -> None:
    assert purging_writes(source, "x.py")


@pytest.mark.parametrize(
    "source",
    [
        "if user.status is AccountStatus.PURGING:\n    pass\n",
        "ok = row.status == 'PURGING'\n",
        "class AccountStatus(StrEnum):\n    PURGING = 'PURGING'\n",
        "status: Literal['ACTIVE', 'DISABLED', 'PURGING']\n",
        "CHECK = \"status IN ('ACTIVE','DISABLED','PURGING')\"\n",
        "WHEN = \"WHEN NOT EXISTS (SELECT 1 FROM users WHERE status = 'PURGING')\"\n",
    ],
)
def test_reading_the_status_is_allowed(source: str) -> None:
    assert purging_writes(source, "x.py") == []
