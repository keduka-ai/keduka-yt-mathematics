"""Headless execution of every lecture notebook (CI + devcontainer smoke).

Contract: every ``lectures/**/*.ipynb`` executes clean in the pinned
environment. ``input()`` cells (the practice prompts) are served canned
values by a kernel-side prelude — the kernel is disposable, and the executed
artifact stays the source notebook plus outputs (no injected cells).

Canned inputs: ``KEDUKA_CI_INPUTS`` env var (JSON list of strings, cycled);
default is 16 small integers.

Usage:
    python scripts/execute_all.py                 # execute all notebooks
    python scripts/execute_all.py --smoke         # devcontainer: env sanity
    python scripts/execute_all.py --timeout 300 --executed-dir /tmp/out
"""
from __future__ import annotations

import argparse
import inspect
import itertools
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ENV_INPUTS = "KEDUKA_CI_INPUTS"
DEFAULT_INPUTS = [str(i) for i in range(1, 17)]


def prelude_source(inputs) -> str:
    """Kernel-side prelude: serve canned values from input() in CI.

    Runs as a plain execute before notebook cells (never saved into the
    artifact). Two patch points, because ipykernel's ``_forward_input``
    rebinds ``builtins.input`` to ``self.raw_input`` for the duration of
    every cell execution:
      * ``builtins.input``  — covers non-cell contexts and unit tests
        (no kernel running, get_ipython() is None);
      * ``kernel.raw_input`` — what ipykernel actually installs during
        cells; the instance attribute shadows the class method.
    Values cycle from ``itertools.cycle`` — deterministic per run.
    """
    vals = [str(v) for v in list(inputs)]
    return (
        "import builtins as _keduka_builtins\n"
        "import itertools as _keduka_itertools\n"
        "from IPython.core.getipython import get_ipython as _keduka_get_ipython\n"
        f"_keduka_inputs = _keduka_itertools.cycle({vals!r})\n"
        "def _keduka_ci_input(prompt=''):\n"
        "    return next(_keduka_inputs)\n"
        "_keduka_builtins.input = _keduka_ci_input\n"
        "_keduka_ip = _keduka_get_ipython()\n"
        "_keduka_kernel = getattr(_keduka_ip, 'kernel', None) if _keduka_ip is not None else None\n"
        "if _keduka_kernel is not None:\n"
        "    _keduka_kernel.raw_input = _keduka_ci_input\n"
    )


def _load_env_inputs() -> list[str]:
    raw = __import__("os").environ.get(ENV_INPUTS)
    if not raw:
        return list(DEFAULT_INPUTS)
    try:
        vals = json.loads(raw)
        if not isinstance(vals, list) or not all(isinstance(v, (str, int, float)) for v in vals):
            raise ValueError
        return [str(v) for v in vals]
    except (ValueError, TypeError):
        print(
            f"execute_all: {ENV_INPUTS} is not a JSON list of values — "
            "using defaults",
            file=sys.stderr,
        )
        return list(DEFAULT_INPUTS)


@dataclass
class ExecResult:
    ok: bool
    path: Path
    error: str = ""
    cell_index: int = -1
    executed_nb: object = None


def _make_ci_client(nb, ci_inputs, timeout: int):
    """NotebookClient that injects the CI input prelude after kernel ready.

    nbclient >= 0.11 folded ExecutePreprocessor into NotebookClient; the
    stable extension point is ``async_start_new_kernel_client`` — after
    super() returns, channels are open and the kernel is ready, so a plain
    execute lands in the kernel namespace without touching the notebook.

    The kernel is launched with the *runner's* interpreter (sys.executable)
    via an explicit kernel_cmd: CI must verify the pinned environment, not
    whatever 'python3' kernelspec the host happens to expose.
    """
    import sys

    from jupyter_client import AsyncKernelManager
    from jupyter_client.kernelspec import KernelSpec
    from nbclient import NotebookClient

    class _CiNotebookClient(NotebookClient):
        def __init__(self, nb, ci_inputs, **kwargs):
            super().__init__(nb, **kwargs)
            self._ci_inputs = list(ci_inputs)

        async def async_start_new_kernel_client(self):
            kc = await super().async_start_new_kernel_client()
            reply = kc.execute(
                prelude_source(self._ci_inputs),
                timeout=10,
            )
            if inspect.isawaitable(reply):
                await reply
            return kc

    # Explicit kernelspec with the runner's interpreter: in jupyter_client 8
    # the provisioner resolves a bare "python" argv via PATH (host python),
    # so the pinned env must be named explicitly to be verified.
    spec = KernelSpec(
        name="python3",
        display_name="Python 3 (CI)",
        language="python",
        argv=[sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
    )
    # AsyncKernelManager: a *blocking* client makes nbclient's per-cell
    # deadline logic dead code (execute() blocks the event loop and consumes
    # the reply itself, so _async_poll_for_reply never sees the timeout).
    km = AsyncKernelManager(kernel_spec=spec)
    return _CiNotebookClient(
        nb,
        km=km,
        ci_inputs=ci_inputs,
        timeout=timeout,
    )


def _last_error_cell_index(nb) -> int:
    """Index of the last code cell carrying an error output (-1 if none)."""
    idx = -1
    for i, c in enumerate(nb.get("cells", [])):
        if c.get("cell_type") == "code" and any(
            o.get("output_type") == "error" for o in c.get("outputs", [])
        ):
            idx = i
    return idx


def _cell_error(e) -> str:
    return f"{e.ename}: {e.evalue}"


def execute_notebook(nb_path: Path | str, timeout: int = 120, inputs=None) -> ExecResult:
    """Execute one notebook headlessly; never raises on per-notebook failure.

    Contract (reviewer-verified): one bad notebook (unreadable file, hung
    cell, dead kernel) is REPORTED as ok=False and the run continues —
    CellTimeoutError and DeadKernelError are NOT CellExecutionError
    subclasses in nbclient 0.11, and nbformat.read can raise on malformed
    JSON, so the guard is an explicit exception catch-all around read+execute.
    """
    from nbclient.exceptions import (
        CellExecutionError,
        CellTimeoutError,
        DeadKernelError,
    )
    from nbformat import read

    nb_path = Path(nb_path)
    nb = None
    try:
        nb = read(str(nb_path), as_version=4)
        ci_inputs = list(inputs) if inputs is not None else _load_env_inputs()
        client = _make_ci_client(nb, ci_inputs, timeout)
        client.execute()
    except (CellExecutionError, CellTimeoutError, DeadKernelError, OSError, ValueError) as e:
        return ExecResult(
            ok=False,
            path=nb_path,
            error=(f"unreadable notebook: {e}"
                   if isinstance(e, (OSError, ValueError)) and not hasattr(e, "ename")
                   else f"{type(e).__name__}: {e}"),
            cell_index=_last_error_cell_index(nb) if nb is not None else -1,
            executed_nb=nb,
        )
    return ExecResult(ok=True, path=nb_path, executed_nb=nb)


def _smoke_notebook():
    """In-memory notebook proving the pinned environment imports + runs."""
    from nbformat.v4 import new_code_cell, new_notebook

    imports = (
        "import ipykernel, IPython, jupyter_client, nbformat\n"
        "import numpy, pandas, matplotlib, scipy\n"
    )
    nb = new_notebook(
        metadata={
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            }
        }
    )
    nb.cells.append(new_code_cell(imports))
    nb.cells.append(new_code_cell("print('keduka math environment ok')"))
    return nb


def _execute_in_memory(nb, timeout: int) -> ExecResult:
    from nbclient.exceptions import CellExecutionError

    ci_inputs = list(_load_env_inputs())
    client = _make_ci_client(nb, ci_inputs, timeout)
    try:
        client.execute()
    except CellExecutionError as e:
        return ExecResult(
            ok=False,
            path=Path("<smoke>"),
            error=_cell_error(e),
            cell_index=_last_error_cell_index(nb),
            executed_nb=nb,
        )
    return ExecResult(ok=True, path=Path("<smoke>"), executed_nb=nb)


def main(argv=None) -> int:
    root_default = Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(root_default))
    ap.add_argument("--smoke", action="store_true",
                    help="devcontainer sanity check only (no lectures needed)")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--executed-dir", default="",
                    help="where executed copies go (default: <root>/.executed)")
    args = ap.parse_args(argv)
    root = Path(args.root)
    executed_dir = Path(args.executed_dir) if args.executed_dir else root / ".executed"

    if args.smoke:
        result = _execute_in_memory(_smoke_notebook(), timeout=args.timeout)
        if result.ok:
            print("execute_all: smoke OK — pinned environment imports and runs")
            return 0
        print(f"execute_all: smoke FAILED — {result.error}", file=sys.stderr)
        return 1

    lectures = root / "lectures"
    nbs = sorted(lectures.rglob("*.ipynb")) if lectures.is_dir() else []
    if not nbs:
        print("execute_all: no notebooks under lectures/ — nothing to execute",
              file=sys.stderr)
        return 2

    failures = 0
    for nb in nbs:
        rel = nb.relative_to(root)
        result = execute_notebook(nb, timeout=args.timeout)
        if result.ok:
            out = executed_dir / nb.relative_to(root)
            out.parent.mkdir(parents=True, exist_ok=True)
            from nbformat import write

            write(result.executed_nb, str(out))
            print(f"PASS {rel} ({len(result.executed_nb.cells)} cells)")
        else:
            failures += 1
            print(
                f"FAIL {rel} — cell {result.cell_index}: {result.error}",
                file=sys.stderr,
            )
    if failures:
        print(f"execute_all: {failures}/{len(nbs)} notebooks failed", file=sys.stderr)
        return 1
    print(f"execute_all: all {len(nbs)} notebooks executed clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
