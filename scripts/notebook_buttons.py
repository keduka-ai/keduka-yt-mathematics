"""Manifest + run-button HTML + README table generator for lecture notebooks.

Single source of truth for the three button URLs (D1): this script consumes
scripts.nb_urls and publishes

  * notebooks.json            — machine manifest (deterministic, no timestamp)
  * buttons/<slug>.html       — one <div class="nb-actions"> per notebook,
                                CSP-clean (no inline <script>/<style>/style=)
  * README.md section         — human table between NB-BUTTONS markers

Usage:
    python scripts/notebook_buttons.py            # regenerate everything
    python scripts/notebook_buttons.py --check    # CI: exit 1 if stale

New notebooks under lectures/**/*.ipynb are picked up automatically (D5) —
no per-notebook configuration exists.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:  # allow `python scripts/notebook_buttons.py`
    sys.path.insert(0, _REPO_ROOT)

from scripts.nb_urls import (  # noqa: E402
    DEFAULT_BRANCH,
    DEFAULT_ORG,
    DEFAULT_REPO,
    build_notebook_urls,
    parse_notebook_ref,
)

README_START = "<!-- NB-BUTTONS:START -->"
README_END = "<!-- NB-BUTTONS:END -->"
_MANIFEST_NAME = "notebooks.json"
_BUTTONS_DIR = "buttons"

_LABELS = {
    "codespaces": "Run in GitHub Codespaces",
    "colab": "Run in Google Colab",
    "download": "Download Notebook",
}


def notebook_title(path: str) -> str:
    """Human title from a notebook slug: drop extension + leading NN- prefix."""
    name = path.rsplit("/", 1)[-1]
    if name.lower().endswith(".ipynb"):
        name = name[: -len(".ipynb")]
    name = re.sub(r"^\d+-", "", name)
    return name.replace("-", " ")


def _relativize(p: Path) -> str:
    parts = p.parts
    if "lectures" in parts:
        return "/".join(parts[parts.index("lectures") :])
    return str(p)


def sanitize_filename(path: str) -> str:
    """Repo-relative notebook path -> buttons/<slug>.html file name.

    Readable slug + sha1(path)[:8] suffix: plain '-'-join is lossy
    (a-b/c.ipynb vs a/b-c.ipynb would collide and overwrite each other).
    Deterministic — no timestamps.
    """
    parts = path.split("/")
    if parts and parts[0] == "lectures":
        parts = parts[1:]
    slug = "-".join(parts)
    if slug.lower().endswith(".ipynb"):
        slug = slug[: -len(".ipynb")]
    digest = hashlib.sha1(path.encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}.html"


def generate_manifest(nb_paths, root: Path | None = None) -> dict:
    """Build the deterministic manifest for a list of notebook paths."""
    entries = {}
    for p in nb_paths:
        rel = _relativize(Path(p))
        ref = parse_notebook_ref(rel)  # raises ValueError on bad paths
        urls = build_notebook_urls(ref)
        entries[ref.path] = {
            "path": ref.path,
            "filename": urls["filename"],
            "title": notebook_title(ref.path),
            "buttons": {k: urls[k] for k in ("codespaces", "colab", "download")},
        }
    return {
        "schema": 1,
        "repo": f"{DEFAULT_ORG}/{DEFAULT_REPO}",
        "branch": DEFAULT_BRANCH,
        "notebooks": [entries[k] for k in sorted(entries)],
    }


def render_buttons_html(entry: dict) -> str:
    """One CSP-clean button block for one notebook manifest entry.

    Every dynamic value is html.escape'd (quote=True) — notebook filenames
    are attacker-influenceable text and must not inject markup.
    """
    e = html.escape
    title = e(entry["title"])
    path = e(entry["path"])
    links = "\n".join(
        f'    <a class="nb-actions__btn nb-actions__btn--{kind}" '
        f'href="{e(entry["buttons"][kind])}"'
        ' target="_blank" rel="noopener noreferrer">'
        f"{_LABELS[kind]}</a>"
        for kind in ("codespaces", "colab", "download")
    )
    return (
        f'<div class="nb-actions" data-notebook="{path}">\n'
        f'  <p class="nb-actions__title">{title}</p>\n'
        f"{links}\n"
        f"</div>\n"
    )


def readme_section(manifest: dict) -> str:
    """Markdown table between the NB-BUTTONS markers."""
    nbs = manifest["notebooks"]
    lines = [README_START, "", "## Run a notebook", ""]
    if not nbs:
        lines += [
            "No notebooks yet — commit a `.ipynb` under `lectures/` and re-run "
            "`python scripts/notebook_buttons.py`.",
            "",
        ]
    else:
        lines += ["| Notebook | Codespaces | Colab | Download |", "|---|---|---|---|"]
        for e in nbs:
            b = e["buttons"]
            # markdown-safe: encode the link target (browsers decode it) and
            # escape '|' in the visible title so table rows cannot break
            target = quote(e["path"], safe="/")
            title = html.escape(e["title"]).replace("|", "\\|")
            lines.append(
                f"| [{title}]({target}) "
                f"| [Codespaces]({b['codespaces']}) | [Colab]({b['colab']}) "
                f"| [Download]({b['download']}) |"
            )
        lines.append("")
    lines.append(README_END)
    return "\n".join(lines)


def _splice_readme(readme_text: str, section: str) -> str:
    if README_START in readme_text and README_END in readme_text:
        return re.sub(
            re.escape(README_START) + r".*?" + re.escape(README_END),
            section.replace("\\", r"\\"),
            readme_text,
            count=1,
            flags=re.S,
        )
    return readme_text.rstrip("\n") + "\n\n" + section + "\n"


def write_outputs(root: Path, manifest: dict, readme: Path) -> None:
    """Write notebooks.json, buttons/*.html (pruning stale) and the README section."""
    root = Path(root)
    (root / _MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    bdir = root / _BUTTONS_DIR
    bdir.mkdir(parents=True, exist_ok=True)
    expected: set[str] = set()
    for e in manifest["notebooks"]:
        fname = sanitize_filename(e["path"])
        expected.add(fname)
        (bdir / fname).write_text(render_buttons_html(e), encoding="utf-8")
    # deleted notebooks must not keep dead button artifacts (reviewer finding)
    for stale in bdir.glob("*.html"):
        if stale.name not in expected:
            stale.unlink()
    readme = Path(readme)
    text = readme.read_text(encoding="utf-8") if readme.exists() else ""
    readme.write_text(_splice_readme(text, readme_section(manifest)), encoding="utf-8")


def _readme_block(readme: Path) -> str | None:
    if not readme.exists():
        return None
    m = re.search(
        re.escape(README_START) + r".*?" + re.escape(README_END),
        readme.read_text(encoding="utf-8"),
        re.S,
    )
    return m.group(0) if m else None


def main(argv=None) -> int:
    root_default = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(root_default))
    ap.add_argument("--check", action="store_true",
                    help="CI mode: exit 1 if generated artifacts are stale")
    args = ap.parse_args(argv)
    root = Path(args.root)

    lectures = root / "lectures"
    nbs = sorted(lectures.rglob("*.ipynb")) if lectures.is_dir() else []
    manifest = generate_manifest(nbs, root=root)
    section = readme_section(manifest)
    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"

    if args.check:
        stale = []
        mfile = root / _MANIFEST_NAME
        if not mfile.exists() or mfile.read_text(encoding="utf-8") != manifest_text:
            stale.append(_MANIFEST_NAME)
        block = _readme_block(root / "README.md")
        if block != section:
            stale.append("README.md section")
        if stale:
            print(f"notebook_buttons: stale artifacts: {', '.join(stale)}", file=sys.stderr)
            print("Run `python scripts/notebook_buttons.py` and commit the diff.", file=sys.stderr)
            return 1
        print(f"notebook_buttons: fresh ({len(nbs)} notebooks)")
        return 0

    write_outputs(root, manifest, root / "README.md")
    print(f"notebook_buttons: wrote {len(nbs)} notebook entries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
