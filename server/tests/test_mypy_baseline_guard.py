"""The type gate must not compare or update a baseline after a tool failure."""
import runpy
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-python-types.py"
ERROR = "src/fde_api/example.py:3: error: bad value  [assignment]\n"
ENTRY = b"src/fde_api/example.py:assignment: bad value\n"


@pytest.mark.parametrize("update", [False, True])
@pytest.mark.parametrize("rc,output", [(1, "No module named mypy"), (2, ERROR)])
def test_invalid_result_preserves_baseline(tmp_path, monkeypatch, capsys, update, rc, output):
    baseline = tmp_path / "baseline.txt"
    baseline.write_bytes(ENTRY)
    main = runpy.run_path(str(SCRIPT))["main"]
    monkeypatch.setitem(main.__globals__, "BASELINE_PATH", baseline)
    monkeypatch.setitem(main.__globals__, "run_mypy", lambda: (rc, output))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)] + (["--update"] if update else []))
    assert main() != 0
    assert output.strip() in capsys.readouterr().err
    assert baseline.read_bytes() == ENTRY


@pytest.mark.parametrize("rc,output,expected", [(0, "", 0), (1, ERROR, 0), (1, ERROR * 2, 1)])
def test_valid_results_still_compare_occurrences(tmp_path, monkeypatch, rc, output, expected):
    baseline = tmp_path / "baseline.txt"
    baseline.write_bytes(ENTRY)
    main = runpy.run_path(str(SCRIPT))["main"]
    monkeypatch.setitem(main.__globals__, "BASELINE_PATH", baseline)
    monkeypatch.setitem(main.__globals__, "run_mypy", lambda: (rc, output))
    monkeypatch.setattr(sys, "argv", [str(SCRIPT)])
    assert main() == expected
