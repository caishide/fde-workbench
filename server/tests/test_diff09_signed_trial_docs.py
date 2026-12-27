# -*- coding: utf-8 -*-
"""L5：DIFF-09 独立验算脚本的文档一致性钉（纯文档，零 DB）。"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO_ROOT / "scripts" / "verify" / "verify_diff09_signed_trial.py"


def _load_script_module():
    spec = importlib.util.spec_from_file_location("verify_diff09_signed_trial", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_verify_script_passes_with_48_signed_amount_cells() -> None:
    proc = subprocess.run(
        [sys.executable, str(_SCRIPT)], capture_output=True, text=True,
        encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "RESULT: ALL PASS" in proc.stdout
    amount_cells = [line for line in proc.stdout.splitlines() if line.startswith("PASS  场景 ")]
    assert len(amount_cells) == 48


def test_malformed_currency_token_fails(tmp_path: Path) -> None:
    module = _load_script_module()
    text = module.SIGNED_PATH.read_text(encoding="utf-8")
    target = tmp_path / "diff09-malformed.md"
    target.write_text(text.replace("¥8,250.00", "¥8,250.009", 1), encoding="utf-8")
    module.SIGNED_PATH = target
    try:
        module.main()
    except ValueError as error:
        assert "金额单元格" in str(error)
    else:
        raise AssertionError("malformed currency token must fail")


def test_duplicate_signed_row_fails(tmp_path: Path) -> None:
    module = _load_script_module()
    text = module.SIGNED_PATH.read_text(encoding="utf-8")
    row = "| 平台 | 30% | ¥8,251.00 | ¥8,251.00 | **¥16,502.00** |"
    marker = "| 平台 | 30% | ¥8,250.00 | ¥8,250.00 | **¥16,500.00** |"
    target = tmp_path / "diff09-duplicate-row.md"
    target.write_text(text.replace(marker, row + "\n" + marker, 1), encoding="utf-8")
    module.SIGNED_PATH = target
    try:
        module.main()
    except ValueError as error:
        assert "重复席位行" in str(error)
    else:
        raise AssertionError("duplicate signed row must fail")


def test_erratum_seat_reason_mapping_is_checked() -> None:
    module = _load_script_module()
    text = module.SIGNED_PATH.read_text(encoding="utf-8")
    swapped = text.replace(
        "区县席原记 `no_district_partner` 应读作 `self_sourced_self_delivered`。",
        "区县席原记 `no_district_partner` 应读作 `no_province_partner`。",
    ).replace(
        "省级席仍记 `no_province_partner`。",
        "省级席仍记 `self_sourced_self_delivered`。",
    )
    assert module._erratum_mapping_is_valid(swapped) is False


def test_whole_order_tamper_fails(tmp_path: Path) -> None:
    module = _load_script_module()
    text = module.SIGNED_PATH.read_text(encoding="utf-8")
    target = tmp_path / "diff09-whole-order-tampered.md"
    target.write_text(text.replace("**¥16,500.00**", "**¥16,501.00**", 1), encoding="utf-8")
    module.SIGNED_PATH = target
    assert module.main() == 1


def test_signed_50_50_milestones_are_pinned() -> None:
    module = _load_script_module()
    text = module.SIGNED_PATH.read_text(encoding="utf-8")
    assert module._milestone_split_is_approved(text) is True
    assert module._milestone_split_is_approved(text.replace("¥27,500.00", "¥27,499.00", 1)) is False
