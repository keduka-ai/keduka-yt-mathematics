"""Import scanner + pin checker for lecture notebooks.

Future notebooks stay covered with zero per-notebook config (D5): every
third-party import in any ``lectures/**/*.ipynb`` must be pinned in
``requirements.txt`` — otherwise this script exits 1 (pre-commit + CI).

Rules:
  * stdlib modules (``sys.stdlib_module_names``) are never required;
  * import name -> PyPI package alias map for the known renames (PIL, yaml,
    sklearn, cv2, bs4, dateutil);
  * anything unknown is REQUIRED (fail-safe), with a small local-modules
    allowlist so repo-internal imports do not break the check;
  * scanning is line-regex based: comments, string literals and malformed
    lines can never crash or false-positive at line start.

Usage:
    python scripts/check_requirements.py [NB.ipynb ...]
    python scripts/check_requirements.py --requirements requirements.txt
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: import name -> PyPI distribution name (lower-cased at compare time)
IMPORT_TO_PACKAGE = {
    "pil": "pillow",
    "yaml": "pyyaml",
    "sklearn": "scikit-learn",
    "cv2": "opencv-python",
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
}

#: repo-internal top-level modules notebooks may import without a pin
LOCAL_MODULES = {"scripts"}

_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_.]*)")
_FROM_RE = re.compile(r"^\s*from\s+([A-Za-z_][A-Za-z0-9_.]*)\s+import\b")
_REQ_LINE_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def iter_notebook_code_lines(nb_path: str | Path):
    """Yield the code lines of every code cell in a notebook file."""
    p = Path(nb_path)
    if not p.exists():
        raise FileNotFoundError(p)
    nb = json.loads(p.read_text(encoding="utf-8"))
    for cell in nb.get("cells", []):
        if cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(source)
        yield from source.splitlines()


def scan_imports(lines) -> set[str]:
    """Top-level import names found in code lines (robust, never raises)."""
    found: set[str] = set()
    for line in lines:
        m = _IMPORT_RE.match(line) or _FROM_RE.match(line)
        if m:
            found.add(m.group(1).split(".")[0])
    return found


def is_stdlib(name: str) -> bool:
    return name in sys.stdlib_module_names


def package_for(import_name: str) -> str:
    # import names are case-sensitive (PIL), package names are not
    return IMPORT_TO_PACKAGE.get(import_name.lower(), import_name)


_PINNED_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==")


def parse_pinned(requirements_text: str) -> set[str]:
    """Distribution names pinned with ``==`` (lower-cased)."""
    pinned: set[str] = set()
    for line in requirements_text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-", "--")):
            continue
        m = _PINNED_RE.match(line)
        if m:
            pinned.add(m.group(1).lower())
    return pinned


def parse_unpinned(requirements_text: str) -> set[str]:
    """Distribution names present but NOT pinned with ``==`` (lower-cased)."""
    all_names: set[str] = set()
    for line in requirements_text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-", "--")):
            continue
        m = _REQ_LINE_RE.match(line)
        if m:
            all_names.add(m.group(1).lower())
    return all_names - parse_pinned(requirements_text)


@dataclass
class CheckReport:
    covered: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)
    unpinned: list[str] = field(default_factory=list)
    no_notebooks: bool = False
    ok: bool = True


def check_requirements(nb_paths, requirements_text: str) -> CheckReport:
    """Check that every notebook import is pinned; return a sorted report."""
    report = CheckReport()
    report.no_notebooks = not nb_paths
    pinned = parse_pinned(requirements_text)
    report.unpinned = sorted(parse_unpinned(requirements_text))
    needed: dict[str, str] = {}  # import name -> distribution name
    for nb in nb_paths:
        for name in scan_imports(iter_notebook_code_lines(nb)):
            if is_stdlib(name) or name in LOCAL_MODULES:
                continue
            needed.setdefault(name, package_for(name))
    for name in sorted(needed):
        if needed[name].lower() in pinned:
            report.covered.append(name)
        else:
            report.missing.append(name)
    covered_pkgs = {needed[n].lower() for n in needed}
    # unused = pinned but imported by no notebook (informational only)
    report.unused = sorted(p for p in pinned if p not in covered_pkgs)
    report.ok = not report.missing and not report.unpinned
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("notebooks", nargs="*", help="notebook paths (default: lectures/**/*.ipynb)")
    ap.add_argument("--requirements", default="requirements.txt")
    args = ap.parse_args(argv)

    root = Path(__file__).resolve().parent.parent
    reqs = root / args.requirements
    if not reqs.exists():
        print(f"ERROR: {reqs} not found", file=sys.stderr)
        return 2
    reqs_text = reqs.read_text(encoding="utf-8")

    nbs = [Path(p) for p in args.notebooks] if args.notebooks else sorted(
        (root / "lectures").rglob("*.ipynb")
    )
    report = check_requirements([str(p) for p in nbs], reqs_text)
    if report.no_notebooks:
        print("check_requirements: no notebooks found — nothing to check.")
        return 0
    print(f"notebooks checked : {len(nbs)}")
    print(f"pinned & covered  : {', '.join(report.covered) or '(none)'}")
    if report.missing:
        print(f"MISSING PINS      : {', '.join(report.missing)}", file=sys.stderr)
        print("Add the missing packages to requirements.txt (pinned ==x.y.z).", file=sys.stderr)
    if report.unpinned:
        print(f"UNPINNED PACKAGES : {', '.join(report.unpinned)}", file=sys.stderr)
        print("Pin them with ==x.y.z — unpinned lines break reproducibility.", file=sys.stderr)
    if report.unused:
        print(f"unused pins       : {', '.join(report.unused)} (informational)")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
