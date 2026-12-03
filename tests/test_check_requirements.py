"""Tests for scripts.check_requirements — import scanner + pin checker.

Guarantee: every third-party import in any lecture notebook is pinned in
requirements.txt, or the commit/CI fails (D5: future notebooks stay covered
with zero per-notebook config).
"""
import json
from pathlib import Path

import pytest

from scripts.check_requirements import (
    check_requirements,
    iter_notebook_code_lines,
    scan_imports,
)


def make_nb(tmp_path: Path, code_cells: list[str], name: str = "nb.ipynb") -> Path:
    cells = [
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": c.splitlines(keepends=True) or [c + "\n"],
        }
        for c in code_cells
    ]
    nb_path = tmp_path / name
    nb_path.write_text(json.dumps({"cells": cells, "metadata": {}}), encoding="utf-8")
    return nb_path


REQS = "numpy==2.4.6\npandas==3.1.1\nmatplotlib==3.11.2\nscipy==1.18.1\n"


class TestScanImports:
    def test_plain_imports(self):
        assert scan_imports(["import numpy", "import pandas"]) == {"numpy", "pandas"}

    def test_from_import(self):
        assert scan_imports(["from numpy.linalg import norm"]) == {"numpy"}

    def test_dotted_import_captures_top_level(self):
        assert scan_imports(["import matplotlib.pyplot as plt"]) == {"matplotlib"}

    def test_as_alias(self):
        assert scan_imports(["import os as _os"]) == {"os"}

    def test_commented_import_not_counted(self):
        assert scan_imports(["# import fakepkg", "#from fakepkg import x"]) == set()

    def test_string_literal_import_not_counted(self):
        assert scan_imports(['print("import fakepkg")']) == set()

    def test_multiline_from_import(self):
        lines = ["from sklearn.feature_extraction import (", "    TfidfVectorizer,", ")"]
        assert scan_imports(lines) == {"sklearn"}

    def test_import_inside_try_block(self):
        lines = ["try:", "    import orjson", "except ImportError:", "    import json"]
        assert scan_imports(lines) == {"orjson", "json"}

    def test_malformed_line_does_not_crash(self):
        assert scan_imports(["import", "from ", "   ", "???", "import numpy"]) == {"numpy"}

    def test_continuation_of_non_import_ignored(self):
        lines = ["x = (", "    1, 2", ")", "import numpy"]
        assert scan_imports(lines) == {"numpy"}

    def test_empty(self):
        assert scan_imports([]) == set()
        assert scan_imports(["print('hi')", "a = 1"]) == set()


class TestIterNotebookCodeLines:
    def test_only_code_cells(self, tmp_path):
        nb_path = make_nb(tmp_path, ["import numpy"])
        # append a markdown cell with an import-looking line
        nb = json.loads(nb_path.read_text())
        nb["cells"].append(
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": ["# Run `import fakepkg` yourself\n"],
            }
        )
        (tmp_path / "nb.ipynb").write_text(json.dumps(nb))
        lines = list(iter_notebook_code_lines(tmp_path / "nb.ipynb"))
        joined = "\n".join(lines)
        assert "import numpy" in joined
        assert "fakepkg" not in joined

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            list(iter_notebook_code_lines(tmp_path / "nope.ipynb"))


class TestCheckRequirements:
    def test_all_covered(self, tmp_path):
        nb = make_nb(tmp_path, ["import numpy", "from pandas import DataFrame"])
        report = check_requirements([str(nb)], REQS)
        assert report.missing == []
        assert "numpy" in report.covered

    def test_missing_pin_reported_sorted(self, tmp_path):
        nb = make_nb(tmp_path, ["import tensorflow", "import torch"])
        report = check_requirements([str(nb)], REQS)
        assert report.missing == ["tensorflow", "torch"]
        assert report.ok is False

    def test_stdlib_never_required(self, tmp_path):
        nb = make_nb(
            tmp_path,
            [
                "import json", "import re", "import math", "import sys",
                "import pathlib", "import datetime", "import statistics",
                "import collections", "import itertools",
            ],
        )
        report = check_requirements([str(nb)], "")
        assert report.missing == []
        assert report.ok is True

    def test_alias_map_pylab_pillow_yaml(self, tmp_path):
        nb = make_nb(tmp_path, ["import PIL", "import yaml"])
        reqs = "Pillow==12.1.0\nPyYAML==6.0.3\n"
        report = check_requirements([str(nb)], reqs)
        assert report.missing == []

    def test_sklearn_maps_to_scikit_learn(self, tmp_path):
        nb = make_nb(tmp_path, ["from sklearn import linear_model"])
        report = check_requirements([str(nb)], "scikit-learn==1.8.0\n")
        assert report.missing == []

    def test_unknown_non_stdlib_is_required_not_silently_ignored(self, tmp_path):
        nb = make_nb(tmp_path, ["import brandnewpkg"])
        report = check_requirements([str(nb)], REQS)
        assert report.missing == ["brandnewpkg"]

    def test_no_notebooks_is_not_an_error_but_says_so(self, tmp_path):
        report = check_requirements([], REQS)
        assert report.ok is True
        assert report.no_notebooks is True

    def test_unpinned_bare_name_fails_check(self, tmp_path):
        nb = make_nb(tmp_path, ["import numpy"])
        report = check_requirements([str(nb)], "numpy\n")  # no == pin
        assert report.ok is False
        assert "numpy" in report.unpinned

    def test_eqeq_pin_passes_check(self, tmp_path):
        nb = make_nb(tmp_path, ["import numpy"])
        report = check_requirements([str(nb)], "numpy==2.4.6\n")
        assert report.ok is True
        assert report.unpinned == []

    def test_deterministic_ordering(self, tmp_path):
        nb = make_nb(tmp_path, ["import torch", "import tensorflow", "import numpy"])
        r1 = check_requirements([str(nb)], REQS)
        r2 = check_requirements([str(nb)], REQS)
        assert r1.missing == r2.missing == ["tensorflow", "torch"]
