"""M3a boundary tests: Brain independence and single-writer rule (static and runtime)."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "pc_agent"
BRAIN = SRC / "brain"
HISTORY = BRAIN / "history.py"

FORBIDDEN_PREFIXES = (
    "PySide6",
    "shiboken6",
    "pc_agent.ui",
    "pc_agent.providers",
    "pc_agent.security",
    "keyring",
    "win32cred",
)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
    return found


def _is_forbidden(module: str) -> bool:
    return any(module == p or module.startswith(p + ".") for p in FORBIDDEN_PREFIXES)


def test_brain_package_exists_with_history_module() -> None:
    assert (BRAIN / "__init__.py").is_file()
    assert HISTORY.is_file()


def test_brain_package_imports_no_qt_ui_provider_or_credential_code() -> None:
    offenders: dict[str, list[str]] = {}
    for path in sorted(BRAIN.rglob("*.py")):
        bad = sorted(m for m in _imported_modules(path) if _is_forbidden(m))
        if bad:
            offenders[path.relative_to(REPO).as_posix()] = bad
    assert offenders == {}


def test_brain_import_does_not_load_qt_at_runtime() -> None:
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    code = (
        "import sys\n"
        "import pc_agent.brain\n"
        "import pc_agent.brain.history\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6')]\n"
        "print(sorted(bad))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"


def test_only_brain_history_references_the_conversations_folder() -> None:
    """Single writer: the folder name and the temp-file prefix appear only in history.py."""
    markers = ('"conversations"', "CONVERSATIONS_DIR_NAME", '".conv-"', "_atomic_write")
    offenders: dict[str, list[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts or path == HISTORY:
            continue
        text = path.read_text(encoding="utf-8")
        hits = [m for m in markers if m in text]
        if hits:
            offenders[path.relative_to(REPO).as_posix()] = hits
    assert offenders == {}


def test_no_other_module_imports_brain_write_internals() -> None:
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts or path == HISTORY:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "pc_agent.brain.history":
                names = {alias.name for alias in node.names}
                assert not names & {"_atomic_write", "_serialise", "_LOCK"}, path
