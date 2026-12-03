"""Tests for scripts.nb_urls — the canonical builder of the three run-button URLs.

Tracer bullet 1: URL shapes + edge cases + security rejections.
Repo-relative notebook path in, (codespaces, colab, download, filename) out.
"""
import pytest

from scripts.nb_urls import (
    DEFAULT_BRANCH,
    DEFAULT_ORG,
    DEFAULT_REPO,
    NotebookRef,
    build_notebook_urls,
    parse_notebook_ref,
)

NB = "lectures/ch01-arithmetic/s01-basic-operations/001-introduction.ipynb"
NB_SPACED = "lectures/ch05 ml/s01 deep learning/001 my notebook.ipynb"
NB_UNICODE = "lectures/ch02/001-über-calculus.ipynb"


class TestParseRef:
    def test_defaults(self):
        ref = parse_notebook_ref(NB)
        assert ref.org == DEFAULT_ORG == "keduka-ai"
        assert ref.repo == DEFAULT_REPO == "keduka-yt-mathematics"
        assert ref.branch == DEFAULT_BRANCH == "main"
        assert ref.path == NB

    def test_leading_slash_stripped(self):
        assert parse_notebook_ref("/" + NB).path == NB

    def test_explicit_org_repo_branch(self):
        ref = parse_notebook_ref(NB, org="o", repo="r", branch="dev")
        assert (ref.org, ref.repo, ref.branch) == ("o", "r", "dev")


class TestParseRefRejections:
    @pytest.mark.parametrize("bad", ["", "   ", "README.md", "notes.txt", None])
    def test_non_ipynb_rejected(self, bad):
        with pytest.raises(ValueError):
            parse_notebook_ref(bad)

    def test_path_traversal_rejected(self):
        with pytest.raises(ValueError):
            parse_notebook_ref("../secret.ipynb")
        with pytest.raises(ValueError):
            parse_notebook_ref("lectures/../../etc/passwd.ipynb")

    def test_absolute_os_path_rejected(self):
        with pytest.raises(ValueError):
            parse_notebook_ref("/etc/passwd.ipynb")

    @pytest.mark.parametrize("bad", ["a/b", "a b/c", "x/y", "o r", "r e", "br an ch"])
    def test_bad_identifiers_rejected(self, bad):
        field = bad
        with pytest.raises(ValueError):
            if "/" in field:
                parse_notebook_ref(NB, org=field)
            elif " " in field:
                parse_notebook_ref(NB, branch=field)

    def test_backslash_rejected(self):
        with pytest.raises(ValueError):
            parse_notebook_ref("lectures\\ch01\\a.ipynb")


class TestBuildUrls:
    def test_codespaces_default_branch(self):
        urls = build_notebook_urls(parse_notebook_ref(NB))
        # quickstart root form — no file deep-link parameter exists
        # (research-verified 2026-12-03; T6 fallback)
        assert urls["codespaces"] == (
            "https://codespaces.new/keduka-ai/keduka-yt-mathematics?quickstart=1"
        )

    def test_codespaces_non_default_branch_uses_tree_form(self):
        urls = build_notebook_urls(parse_notebook_ref(NB, branch="dev"))
        assert urls["codespaces"] == (
            "https://codespaces.new/keduka-ai/keduka-yt-mathematics/tree/dev?quickstart=1"
        )

    def test_colab(self):
        urls = build_notebook_urls(parse_notebook_ref(NB))
        assert urls["colab"] == (
            "https://colab.research.google.com/github/keduka-ai/keduka-yt-mathematics"
            "/blob/main/" + NB
        )

    def test_download(self):
        urls = build_notebook_urls(parse_notebook_ref(NB))
        assert urls["download"] == (
            "https://raw.githubusercontent.com/keduka-ai/keduka-yt-mathematics/main/" + NB
        )
        assert urls["filename"] == "001-introduction.ipynb"

    def test_space_in_path_percent_encoded_everywhere(self):
        urls = build_notebook_urls(parse_notebook_ref(NB_SPACED))
        assert "001%20my%20notebook.ipynb" in urls["colab"]
        assert "001%20my%20notebook.ipynb" in urls["download"]
        assert "001 my notebook.ipynb" not in urls["colab"]
        assert urls["filename"] == "001 my notebook.ipynb"

    def test_unicode_in_path_percent_encoded_utf8(self):
        urls = build_notebook_urls(parse_notebook_ref(NB_UNICODE))
        assert "%C3%BCber" in urls["colab"]
        assert "%C3%BCber" in urls["download"]

    def test_keys_are_exactly_the_three_buttons_plus_filename(self):
        urls = build_notebook_urls(parse_notebook_ref(NB))
        assert set(urls) == {"codespaces", "colab", "download", "filename"}

    def test_deterministic(self):
        a = build_notebook_urls(parse_notebook_ref(NB))
        b = build_notebook_urls(parse_notebook_ref(NB))
        assert a == b
