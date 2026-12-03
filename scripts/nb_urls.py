"""Canonical builder for the three run-button URLs of a lecture notebook.

One tested function, no I/O, no network. Every surface that renders a
"Run in Codespaces / Run in Colab / Download" button goes through here so
the URL scheme cannot drift between the YT repo, the platform and the CI.

URL scheme (D2 verdict — research-verified 2026-12-03, see
.docs/plans notebook-run-buttons research appendix):
  codespaces  https://codespaces.new/{org}/{repo}[ /tree/{branch}]?quickstart=1
              (quickstart resume-or-create page; NO file deep-link parameter
              exists in any documented form — per-notebook entry point is
              the README "Run a notebook" table)
  colab       https://colab.research.google.com/github/{org}/{repo}/blob/{branch}/{path}
  download    https://raw.githubusercontent.com/{org}/{repo}/{branch}/{path}
              (plain href — no download attr: ignored cross-origin per MDN)

Security contract:
  * paths are repo-relative and must live under ``lectures/`` — absolute
    paths and ``..`` traversal are rejected, not sanitized;
  * org/repo/branch must be GitHub slugs (``[A-Za-z0-9._-]+``) — spaces and
    slashes cannot smuggle a host or scheme into the URLs;
  * every URL component is percent-encoded (UTF-8), ``/`` kept as separator.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

DEFAULT_ORG = "keduka-ai"
DEFAULT_REPO = "keduka-yt-mathematics"
DEFAULT_BRANCH = "main"
LECTURES_ROOT = "lectures/"

_SLUG = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class NotebookRef:
    """A notebook in the companion repo: repo-relative path + coordinates."""

    org: str
    repo: str
    branch: str
    path: str


def _check_slug(name: str, value: str) -> None:
    if not _SLUG.match(value or ""):
        raise ValueError(f"{name} must be a GitHub slug [A-Za-z0-9._-]+, got {value!r}")


def parse_notebook_ref(
    path: str,
    org: str = DEFAULT_ORG,
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
) -> NotebookRef:
    """Validate a repo-relative notebook path and repo coordinates.

    Raises ValueError on anything that is not a clean, ``lectures/``-relative
    ``.ipynb`` path with slug-safe org/repo/branch.
    """
    _check_slug("org", org)
    _check_slug("repo", repo)
    _check_slug("branch", branch)

    if not path or not isinstance(path, str) or not path.strip():
        raise ValueError("notebook path is empty")
    if "\\" in path:
        raise ValueError(f"backslash in notebook path: {path!r}")
    p = path.strip()
    if p.startswith("/"):
        p = p[1:]
    if ".." in p.split("/"):
        raise ValueError(f"path traversal in notebook path: {path!r}")
    if not p.lower().endswith(".ipynb"):
        raise ValueError(f"not a notebook path: {path!r}")
    if not p.startswith(LECTURES_ROOT):
        raise ValueError(f"notebook must live under {LECTURES_ROOT!r}: {path!r}")
    return NotebookRef(org=org, repo=repo, branch=branch, path=p)


def _q(path: str) -> str:
    """Percent-encode a repo-relative path (UTF-8, keep ``/``)."""
    return quote(path, safe="/")


def build_notebook_urls(ref: NotebookRef) -> dict[str, str]:
    """Return the three canonical button URLs + the download filename.

    Keys: ``codespaces``, ``colab``, ``download``, ``filename``.
    """
    q = _q(ref.path)
    if ref.branch == DEFAULT_BRANCH:
        codespaces = f"https://codespaces.new/{ref.org}/{ref.repo}?quickstart=1"
    else:
        codespaces = (
            f"https://codespaces.new/{ref.org}/{ref.repo}/tree/{ref.branch}?quickstart=1"
        )
    return {
        "codespaces": codespaces,
        "colab": (
            f"https://colab.research.google.com/github/{ref.org}/{ref.repo}"
            f"/blob/{ref.branch}/{q}"
        ),
        "download": (
            f"https://raw.githubusercontent.com/{ref.org}/{ref.repo}/{ref.branch}/{q}"
        ),
        "filename": ref.path.rsplit("/", 1)[-1],
    }
