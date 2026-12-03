"""Tests for scripts.notebook_buttons — manifest + button HTML + README table.

Security contract under test:
  * every dynamic value (title, path, href) is html.escape'd (quote=True) —
    a notebook filename is attacker-influenceable text and must not inject
    tags or break out of attributes;
  * generated HTML contains NO inline <script>, NO <style>, NO style= attrs
    (platform CSP: nonces only on inline tags; we ship zero inline tags).
"""
import html
import json
from pathlib import Path

import pytest

from scripts.notebook_buttons import (
    README_END,
    README_START,
    generate_manifest,
    notebook_title,
    readme_section,
    render_buttons_html,
    sanitize_filename,
    write_outputs,
)

NB = "lectures/ch01-arithmetic/s01-basic-operations/001-introduction.ipynb"
NB_XSS = 'lectures/ch01/001-"><img src=x onerror=alert(1)>.ipynb'


class TestNotebookTitle:
    def test_strips_number_prefix_and_hyphens(self):
        assert notebook_title("001-introduction-to-fundamental-operations.ipynb") == (
            "introduction to fundamental operations"
        )

    def test_no_number_prefix(self):
        assert notebook_title("my-note.ipynb") == "my note"

    def test_multiple_dashes(self):
        assert notebook_title("002-a-b-c.ipynb") == "a b c"


class TestGenerateManifest:
    def test_entry_shape_and_ordering(self, tmp_path):
        for p in [
            "lectures/ch02/b.ipynb",
            "lectures/ch01/a.ipynb",
        ]:
            f = tmp_path / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("{}")
        manifest = generate_manifest([tmp_path / "lectures/ch01/a.ipynb",
                                      tmp_path / "lectures/ch02/b.ipynb"])
        assert manifest["schema"] == 1
        paths = [e["path"] for e in manifest["notebooks"]]
        assert paths == sorted(paths)
        entry = manifest["notebooks"][0]
        assert set(entry) == {"path", "filename", "title", "buttons"}
        assert set(entry["buttons"]) == {"codespaces", "colab", "download"}
        assert entry["buttons"]["codespaces"].startswith("https://codespaces.new/")
        assert entry["buttons"]["colab"].startswith("https://colab.research.google.com/github/")
        assert entry["buttons"]["download"].startswith("https://raw.githubusercontent.com/")

    def test_empty_notebook_list(self):
        manifest = generate_manifest([])
        assert manifest["notebooks"] == []
        assert manifest["schema"] == 1

    def test_deterministic_no_timestamp(self, tmp_path):
        (tmp_path / "lectures/ch01").mkdir(parents=True)
        (tmp_path / "lectures/ch01/a.ipynb").write_text("{}")
        a = json.dumps(generate_manifest([tmp_path / "lectures/ch01/a.ipynb"]), sort_keys=True)
        b = json.dumps(generate_manifest([tmp_path / "lectures/ch01/a.ipynb"]), sort_keys=True)
        assert a == b


class TestRenderButtonsHtml:
    def test_three_links_with_targets_and_rel(self, tmp_path):
        manifest = _manifest_one(NB)
        page = render_buttons_html(manifest["notebooks"][0])
        assert page.count("<a ") == 3
        assert 'target="_blank"' in page
        assert 'rel="noopener noreferrer"' in page
        assert "codespaces.new" in page
        assert "colab.research.google.com" in page
        assert "raw.githubusercontent.com" in page

    def test_xss_filename_neutralized(self, tmp_path):
        from html.parser import HTMLParser

        class TagCounter(HTMLParser):
            def __init__(self):
                super().__init__()
                self.tags: list[str] = []

            def handle_starttag(self, tag, attrs):
                self.tags.append(tag)

        manifest = _manifest_one(NB_XSS)
        page = render_buttons_html(manifest["notebooks"][0])
        parser = TagCounter()
        parser.feed(page)
        # the injected <img> must not exist as a live element
        assert "img" not in parser.tags
        assert "script" not in parser.tags
        assert parser.tags.count("a") == 3

    def test_no_inline_script_style_or_style_attr(self, tmp_path):
        for nb in (NB, NB_XSS):
            page = render_buttons_html(_manifest_one(nb)["notebooks"][0])
            assert "<script" not in page.lower()
            assert "<style" not in page.lower()
            assert "style=" not in page

    def test_download_has_no_download_attr(self, tmp_path):
        # <a download> is ignored for cross-origin URLs (MDN, research-verified)
        page = render_buttons_html(_manifest_one(NB)["notebooks"][0])
        assert "download=" not in page


class TestReadmeSection:
    def test_table_rows_and_markers(self, tmp_path):
        manifest = _manifest_one(NB)
        section = readme_section(manifest)
        assert README_START in section and README_END in section
        assert "| Notebook |" in section
        assert NB in section or html.escape(NB) in section
        assert section.count("[Codespaces]") == 1

    def test_empty_manifest_note(self):
        section = readme_section({"schema": 1, "repo": "o/r", "branch": "main", "notebooks": []})
        assert "no notebooks" in section.lower()


class TestSanitizeAndWrite:
    def test_sanitize_filename_readable_and_deterministic(self):
        s1 = sanitize_filename("lectures/ch01-arithmetic/s01/001-a.ipynb")
        s2 = sanitize_filename("lectures/ch01-arithmetic/s01/001-a.ipynb")
        assert s1 == s2
        assert s1.startswith("ch01-arithmetic-s01-001-a-")
        assert s1.endswith(".html")

    def test_sanitize_filename_no_collisions_for_confusing_paths(self):
        a = sanitize_filename("lectures/a-b/c.ipynb")
        b = sanitize_filename("lectures/a/b-c.ipynb")
        assert a != b, "distinct notebooks must not map to one button file"

    def test_write_outputs_creates_all_files(self, tmp_path):
        nbs = [tmp_path / NB]
        manifest = generate_manifest(nbs)
        readme = tmp_path / "README.md"
        readme.write_text("# Repo\n\ncontent\n")
        write_outputs(tmp_path, manifest, readme)
        m = json.loads((tmp_path / "notebooks.json").read_text())
        assert m["schema"] == 1
        btn = tmp_path / "buttons" / sanitize_filename(NB)
        assert btn.exists()
        text = readme.read_text()
        assert README_START in text and README_END in text

    def test_write_outputs_idempotent(self, tmp_path):
        nbs = [tmp_path / NB]
        readme = tmp_path / "README.md"
        readme.write_text("# Repo\n")
        write_outputs(tmp_path, generate_manifest(nbs), readme)
        first = (tmp_path / "notebooks.json").read_text() + readme.read_text()
        write_outputs(tmp_path, generate_manifest(nbs), readme)
        second = (tmp_path / "notebooks.json").read_text() + readme.read_text()
        assert first == second
        assert readme.read_text().count(README_START) == 1

    def test_write_outputs_prunes_stale_button_files(self, tmp_path):
        from scripts.notebook_buttons import generate_manifest, write_outputs

        nb_a = tmp_path / "lectures/ch01/a.ipynb"
        nb_b = tmp_path / "lectures/ch01/b.ipynb"
        for nb in (nb_a, nb_b):
            nb.parent.mkdir(parents=True, exist_ok=True)
            nb.write_text("{}")
        readme = tmp_path / "README.md"
        readme.write_text("# Repo\n")
        write_outputs(tmp_path, generate_manifest([nb_a, nb_b], root=tmp_path), readme)
        assert len(list((tmp_path / "buttons").glob("*.html"))) == 2
        # notebook b removed → its button file must be pruned on next write
        nb_b.unlink()
        write_outputs(tmp_path, generate_manifest([nb_a], root=tmp_path), readme)
        assert len(list((tmp_path / "buttons").glob("*.html"))) == 1

    def test_readme_section_markdown_safe(self, tmp_path):
        from scripts.notebook_buttons import readme_section

        manifest = _manifest_one("lectures/ch01/001-a]b|x.ipynb")
        section = readme_section(manifest)
        row = [ln for ln in section.splitlines() if ln.startswith("| [")][0]
        # a raw ']' or '|' inside the link target would break the table row
        target = row.split("](")[1].rsplit(" |", 1)[0]
        assert "]" not in target
        assert "|" not in target

    def test_write_outputs_replaces_stale_section_only(self, tmp_path):
        readme = tmp_path / "README.md"
        readme.write_text(
            f"before\n{README_START}\nSTALE JUNK\n{README_END}\nafter\n"
        )
        write_outputs(tmp_path, generate_manifest([tmp_path / NB]), readme)
        text = readme.read_text()
        assert "STALE JUNK" not in text
        assert "before" in text and "after" in text


class TestCliCheckMode:
    def _make_repo(self, tmp_path):
        from scripts.notebook_buttons import generate_manifest, write_outputs

        nb = tmp_path / NB
        nb.parent.mkdir(parents=True, exist_ok=True)
        nb.write_text("{}")
        readme = tmp_path / "README.md"
        readme.write_text("# Repo\n")
        write_outputs(tmp_path, generate_manifest([nb], root=tmp_path), readme)
        return readme

    def test_check_fresh_exits_zero(self, tmp_path):
        from scripts.notebook_buttons import main

        self._make_repo(tmp_path)
        assert main(["--check", "--root", str(tmp_path)]) == 0

    def test_check_stale_manifest_exits_one(self, tmp_path):
        from scripts.notebook_buttons import main

        self._make_repo(tmp_path)
        mfile = tmp_path / "notebooks.json"
        mfile.write_text(mfile.read_text().replace('"schema": 1', '"schema": 99'))
        assert main(["--check", "--root", str(tmp_path)]) == 1

    def test_check_stale_readme_section_exits_one(self, tmp_path):
        from scripts.notebook_buttons import main

        readme = self._make_repo(tmp_path)
        text = readme.read_text().replace(README_START, README_START + " STALE")
        readme.write_text(text)
        assert main(["--check", "--root", str(tmp_path)]) == 1


def _manifest_one(nb_path: str) -> dict:
    """Manifest for a single real notebook path (no file needed on disk)."""
    from scripts.nb_urls import parse_notebook_ref, build_notebook_urls

    ref = parse_notebook_ref(nb_path)
    return {
        "schema": 1,
        "repo": f"{ref.org}/{ref.repo}",
        "branch": ref.branch,
        "notebooks": [
            {
                "path": ref.path,
                "filename": ref.path.rsplit("/", 1)[-1],
                "title": notebook_title(ref.path),
                "buttons": build_notebook_urls(ref),
            }
        ],
    }
