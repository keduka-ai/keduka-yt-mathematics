"""Tests for scripts.execute_all — headless notebook execution (D3 verdict H).

Contract: every lectures/**/*.ipynb executes clean in the pinned environment.
input() cells are served canned values by a kernel-side prelude (the kernel is
disposable; the executed artifact stays byte-identical to the source notebook
apart from outputs).

Kernel-launching tests are marked with `kernel` — they are the only slow
tests (~5-10s each) and run in CI on every push.
"""
import builtins
import json
from pathlib import Path

import pytest

from scripts.execute_all import (
    execute_notebook,
    main,
    prelude_source,
)


def make_nb(path: Path, code_cells: list[str]) -> Path:
    cells = [
        {
            "cell_type": "code",
            "id": f"c{i}",
            "execution_count": None,
            "metadata": {},
            "outputs": [],
            "source": c.splitlines(keepends=True) or [c + "\n"],
        }
        for i, c in enumerate(code_cells)
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "cells": cells,
                "metadata": {
                    "kernelspec": {
                        "display_name": "Python 3",
                        "language": "python",
                        "name": "python3",
                    }
                },
                "nbformat": 4,
                "nbformat_minor": 5,
            }
        ),
        encoding="utf-8",
    )
    return path


class TestPrelude:
    def test_prelude_serves_canned_inputs_and_cycles(self):
        original = builtins.input
        try:
            ns = {}
            exec(prelude_source(["42", "7"]), ns)
            assert builtins.input("n: ") == "42"
            assert builtins.input("n: ") == "7"
            assert builtins.input("n: ") == "42"  # cycles when exhausted
        finally:
            builtins.input = original

    def test_prelude_prompt_argument_ignored(self):
        original = builtins.input
        try:
            ns = {}
            exec(prelude_source(["1"]), ns)
            assert builtins.input("Enter first number:") == "1"
        finally:
            builtins.input = original

    def test_prelude_source_is_deterministic(self):
        assert prelude_source(["1", "2"]) == prelude_source(["1", "2"])


class TestExecuteNotebook:
    def test_failing_cell_reported_not_raised(self, tmp_path, kernel):
        nb = make_nb(
            tmp_path / "bad.ipynb",
            ["x = 1", "y = x / 0"],
        )
        result = execute_notebook(nb, timeout=60)
        assert result.ok is False
        assert "ZeroDivisionError" in result.error
        assert result.cell_index == 1

    def test_malformed_notebook_reported_not_raised(self, tmp_path, kernel):
        bad = tmp_path / "bad-json.ipynb"
        bad.write_text("{ not valid json", encoding="utf-8")
        result = execute_notebook(bad, timeout=60)
        assert result.ok is False
        assert "unreadable" in result.error.lower()

    def test_hung_cell_times_out_reported_not_raised(self, tmp_path, kernel):
        nb = make_nb(tmp_path / "hang.ipynb", ["import time", "time.sleep(30)"])
        result = execute_notebook(nb, timeout=5)
        assert result.ok is False
        assert "timeout" in result.error.lower() or "timed out" in result.error.lower()

    def test_clean_notebook_executes(self, tmp_path, kernel):
        nb = make_nb(tmp_path / "ok.ipynb", ["print(1 + 1)"])
        result = execute_notebook(nb, timeout=60)
        assert result.ok is True
        executed = result.executed_nb
        out = executed.cells[0]["outputs"][0]
        assert "2" in out.get("text", "")

    def test_input_cell_served_canned_value(self, tmp_path, kernel, monkeypatch):
        monkeypatch.setenv("KEDUKA_CI_INPUTS", json.dumps(["11", "22"]))
        nb = make_nb(
            tmp_path / "inp.ipynb",
            ["a = int(input('a: '))\nb = int(input('b: '))\nprint(a + b)"],
        )
        result = execute_notebook(nb, timeout=60)
        assert result.ok is True, result.error
        out = result.executed_nb.cells[0]["outputs"][0]
        assert "33" in out.get("text", "")


class TestMain:
    def test_no_notebooks_exits_2(self, tmp_path):
        (tmp_path / "lectures").mkdir()
        assert main(["--root", str(tmp_path)]) == 2

    def test_all_pass_writes_executed_copies(self, tmp_path, kernel):
        make_nb(tmp_path / "lectures/ch01/a.ipynb", ["print('hi')"])
        out = tmp_path / ".executed"
        assert main(["--root", str(tmp_path), "--executed-dir", str(out)]) == 0
        assert (out / "lectures/ch01/a.ipynb").exists()

    def test_failure_exits_1_and_reports_path(self, tmp_path, kernel, capsys):
        make_nb(tmp_path / "lectures/ch01/a.ipynb", ["print('ok')"])
        make_nb(tmp_path / "lectures/ch02/b.ipynb", ["1 / 0"])
        assert main(["--root", str(tmp_path)]) == 1
        err = capsys.readouterr().err
        assert "ch02/b.ipynb" in err

    def test_one_bad_notebook_does_not_stop_the_run(self, tmp_path, kernel, capsys):
        bad = tmp_path / "lectures/ch01/a.ipynb"
        bad.parent.mkdir(parents=True)
        bad.write_text("{ broken", encoding="utf-8")
        make_nb(tmp_path / "lectures/ch02/b.ipynb", ["print('ok')"])
        assert main(["--root", str(tmp_path)]) == 1
        result = capsys.readouterr()  # single read — the buffer is consumed
        assert "PASS" in result.out and "ch02/b.ipynb" in result.out  # good one still ran
        combined = result.out + result.err
        assert "FAIL" in combined and "ch01/a.ipynb" in combined

    def test_smoke_mode_exits_0_without_notebooks(self, tmp_path, kernel):
        assert main(["--root", str(tmp_path), "--smoke"]) == 0
