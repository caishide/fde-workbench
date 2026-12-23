"""业务效果计量（协议 v0 §1 算分的最小实现，2026-12-23 OWNER 拍板 P0-2）。

口径唯一来源：``docs/architecture/交付效果评测协议-v0.md`` §1/§2；本模块只实现
§1 的机械算分与 §2 的 result 形状（最小面），不改写任何口径文本。

纪律（全部承自协议与《对齐改造清单-2026-12-22》§二.A）：

- **数值原件不落库**：kpi / kpi_baseline / kpi_oracle 由提交方随 decide 请求
  传入、即算即弃，库里只存计算结果（归一比率）与口径指针（oracle_uri +
  sha256）——B#25「评测真相/参考解不入库」；原件走 project_evidence 证据链。
- **无 oracle ⇒ insufficient_data**：缺任一输入（kpi / kpi_baseline /
  kpi_oracle）合法出参，不出分、不阻断 G9「业务结果三选一」（协议 §1 纪律，
  与 ``metrics/service.py::insufficient_data`` 同名先例同构）。
- **incidents 非空 ⇒ uplift ≤ 0** 一票封顶；``uplift_bounded = max(-1, uplift)``。
- **span = kpi_oracle − kpi_baseline = 0 ⇒ 返回 0**，不除零。
- **截断不四舍五入**（ROUND_DOWN，防 0.7999 侥幸过线），4 位小数字符串存储。
- **PASS 线 0.8 是协议上游参考值**：待首个试点真实数据校准（协议纪律——不得
  直接照抄），本模块只输出 ``uplift_pass_line_met`` 参考判定位，不作为门禁
  强制（门禁口径在 seeds/gates.json exit_condition，人类核验适用）。
- **malformed 输入 fail-closed 400**（非有限数/形状错），与「合法缺件 ⇒
  insufficient_data」严格区分——「没提供」与「提供坏了」是两件事。
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Mapping

ENGINE_VERSION = "1"
STATUS_SCORED = "scored"
STATUS_INSUFFICIENT_DATA = "insufficient_data"
SCOPES = ("simulation", "live")
# 协议 §1 PASS 线（上游参考值）——仅作参考判定位输出，待我方试点数据校准。
PASS_LINE_REFERENCE = Decimal("0.8")
_QUANT = Decimal("0.0001")
_MAX_INCIDENTS = 10
_INCIDENT_LEN = 200
_WINDOW_LEN = 200
_ORACLE_URI_LEN = 500
_HEX64_RE = re.compile(r"[0-9a-fA-F]{64}")


class BusinessEffectError(ValueError):
    """形状/数值非法（fail-closed 400；与「合法缺件 ⇒ insufficient_data」区分）。"""


def _to_decimal(value: Any, field: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise BusinessEffectError(f"{field} 必须是数字。")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, float)):
        number = Decimal(str(value))
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation as error:
            raise BusinessEffectError(f"{field} 不是可解析数字：{value!r}。") from error
    else:
        raise BusinessEffectError(f"{field} 必须是数字。")
    if not number.is_finite():
        raise BusinessEffectError(f"{field} 必须是有限数字（拒绝 NaN/Inf）。")
    return number


def _validated_incidents(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BusinessEffectError("incidents 必须是字符串数组。")
    if len(raw) > _MAX_INCIDENTS:
        raise BusinessEffectError(f"incidents 最多 {_MAX_INCIDENTS} 条。")
    cleaned: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip() or len(item.strip()) > _INCIDENT_LEN:
            raise BusinessEffectError(
                f"incidents 每条须为 1–{_INCIDENT_LEN} 字符的说明。"
            )
        cleaned.append(item.strip())
    return cleaned


def _validated_window_note(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > _WINDOW_LEN:
        raise BusinessEffectError(f"window_note 须为 1–{_WINDOW_LEN} 字符的说明。")
    return raw.strip()


def _validated_oracle_pointer(uri: Any, sha256: Any) -> tuple[str, str]:
    if not isinstance(uri, str) or not uri.strip() or len(uri.strip()) > _ORACLE_URI_LEN:
        raise BusinessEffectError(
            f"oracle_uri 须为 1–{_ORACLE_URI_LEN} 字符的出处指针（出分必填——指标溯源）。"
        )
    if not isinstance(sha256, str) or not _HEX64_RE.fullmatch(sha256):
        raise BusinessEffectError("oracle_sha256 须为 64 位十六进制指纹。")
    return uri.strip(), sha256


def _validated_scope(raw: Any) -> str:
    if raw not in SCOPES:
        raise BusinessEffectError(
            f"scope 必须是 {' / '.join(SCOPES)}（simulation 不冒充真实数据）。"
        )
    return raw


def _score(
    kpi: Any, kpi_baseline: Any, kpi_oracle: Any, incidents: list[str]
) -> Decimal:
    """协议 §1 逐字机械实现（输入形状已由调用方校验）。"""
    value = _to_decimal(kpi, "kpi")
    baseline = _to_decimal(kpi_baseline, "kpi_baseline")
    oracle = _to_decimal(kpi_oracle, "kpi_oracle")
    try:
        span = oracle - baseline
        if span == 0:
            uplift = Decimal(0)
        else:
            uplift = (value - baseline) / span
        if incidents:
            uplift = min(uplift, Decimal(0))
        return max(Decimal(-1), uplift).quantize(_QUANT, rounding=ROUND_DOWN)
    except (InvalidOperation, ValueError, OverflowError) as error:
        # 超出 Decimal 计算域（如 1e999999 级数字）＝形状合法但不可计算，
        # fail-closed 与 malformed 同处置，不静默出分。
        raise BusinessEffectError(f"数值超出可计算范围：{error}") from error


def build_business_effect(block: Mapping[str, Any]) -> dict[str, Any]:
    """校验 decide 提交面的 ``effect_metric`` 块并产出 gates 表列值。

    返回 ``{"effect_oracle_uri", "effect_oracle_sha256", "effect_window_note",
    "effect_metric_status", "effect_metric_json"}``——调用方逐列 setattr 到
    Gate 行（全部可空列；历史行/未提交块保持 NULL 读时兼容）。
    ``BusinessEffectError`` 由调用方映射为 400 invalid_request。
    """
    if not isinstance(block, dict):
        raise BusinessEffectError("effect_metric 必须是对象。")
    incidents = _validated_incidents(block.get("incidents"))
    window_note = _validated_window_note(block.get("window_note"))
    scope_raw = block.get("scope")
    if scope_raw is not None:
        scope_raw = _validated_scope(scope_raw)

    provided = {
        name: block.get(name)
        for name in ("kpi", "kpi_baseline", "kpi_oracle")
        if block.get(name) is not None
    }
    missing = [
        name for name in ("kpi", "kpi_baseline", "kpi_oracle") if name not in provided
    ]
    oracle_uri = block.get("oracle_uri")
    oracle_sha = block.get("oracle_sha256")
    pointer_given = oracle_uri is not None or oracle_sha is not None
    if missing:
        # 已提供的数字先做形状校验（malformed fail-closed）——「没提供」走
        # 合法 insufficient_data，「提供坏了」一律 400，两者不得混淆。
        for name, value in provided.items():
            _to_decimal(value, name)
        if pointer_given:
            pointer_uri, pointer_sha = _validated_oracle_pointer(oracle_uri, oracle_sha)
        else:
            pointer_uri, pointer_sha = None, None
        record: dict[str, Any] = {
            "status": STATUS_INSUFFICIENT_DATA,
            "engine_version": ENGINE_VERSION,
            "computed_at": datetime.now(UTC).isoformat(),
            "missing": missing,
            "note": "无 oracle 不得出分（协议 §1）；缺件合法，不阻断 G9 三选一。",
        }
        return {
            "effect_oracle_uri": pointer_uri,
            "effect_oracle_sha256": pointer_sha,
            "effect_window_note": window_note,
            "effect_metric_status": STATUS_INSUFFICIENT_DATA,
            "effect_metric_json": record,
        }

    # 出分路径：fail-closed 全量校验（缺指针/坏形状一律 400，不静默降级）。
    pointer_uri, pointer_sha = _validated_oracle_pointer(oracle_uri, oracle_sha)
    scope = scope_raw if scope_raw is not None else None
    if scope is None:
        raise BusinessEffectError(
            f"scope 必填（{' / '.join(SCOPES)}）——simulation 不冒充真实数据。"
        )
    bounded = _score(
        provided["kpi"], provided["kpi_baseline"], provided["kpi_oracle"], incidents
    )
    record = {
        "status": STATUS_SCORED,
        "uplift_bounded": str(bounded),
        "uplift_pass_line_met": bool(bounded >= PASS_LINE_REFERENCE and not incidents),
        "incidents": incidents,
        "incidents_count": len(incidents),
        "scope": scope,
        "engine_version": ENGINE_VERSION,
        "computed_at": datetime.now(UTC).isoformat(),
        "pass_line_reference": str(PASS_LINE_REFERENCE),
    }
    return {
        "effect_oracle_uri": pointer_uri,
        "effect_oracle_sha256": pointer_sha,
        "effect_window_note": window_note,
        "effect_metric_status": STATUS_SCORED,
        "effect_metric_json": record,
    }
