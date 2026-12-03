"""Contract test: scripts/ must be installable from requirements.txt alone.

CI installs ONLY requirements.txt (+ pytest) and then runs scripts/execute_all.py
in a clean environment. Every third-party import in scripts/*.py must therefore
be pinned in requirements.txt — this test is the guard against reviewer finding
F1 (nbclient missing from the pins, clean-install ModuleNotFoundError).
"""
import re
import sys
from pathlib import Path

from scripts.check_requirements import parse_pinned, package_for

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
_IMPORT_RE = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_.]*)")


def test_script_imports_are_pinned_or_stdlib():
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    pinned = parse_pinned(reqs)
    unpinned = []
    for py in sorted(SCRIPTS.glob("*.py")):
        if py.name == "__init__.py":
            continue
        for line in py.read_text(encoding="utf-8").splitlines():
            m = _IMPORT_RE.match(line)
            if not m:
                continue
            top = m.group(1).split(".")[0]
            if top in sys.stdlib_module_names or top == "scripts":
                continue
            if package_for(top).lower() not in pinned:
                unpinned.append(f"{py.name}: {top}")
    assert not unpinned, f"scripts import unpinned packages: {unpinned}"
