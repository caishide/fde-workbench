"""Harness Verification 环（P-H2）：节点结算前的验证器钩子。

2026-12-21 设计建议 + 2026-12-24 决策单 D5：节点可选字段 `verify`，首版闭集只
有 `{"type": "dry_validate"}`——把节点产物里的候选条目数组（payload["proposed_json"]）
送 ontology-service 的纯候选预检（零状态变更），`verdict == "pass"` 才允许节点落
succeeded；任何不通过（verdict 非 pass / 载荷缺键 / 无活跃绑定 / 服务不可用）一律
fail-closed 落节点 failed，并在同批事务里落 `workflow_node_verify_failed` 事件。

不变量：
- 未配置 verify 的节点走原路径（零行为变化）；
- 验证失败不消耗 max_retries（retryable=False，一次派发即终止）；
- 验证器本身不写任何业务状态（dry_validate 是只读预检）。
"""

from __future__ import annotations

from typing import Any, NoReturn

from sqlalchemy import select

from fde_api.auth.models import User
from fde_api.extensions import db
from fde_api.integrations.models import ProjectOntologyBinding
from fde_api.projects.events import record_event
from fde_api.workflows.constants import _NodeFailure
from fde_api.workflows.definition_service import VERIFY_TYPES
from fde_api.workflows.models import WorkflowRun

_VERIFY_FAILURE_CODE = "verify_failed"
_EVENT_NAME = "workflow_node_verify_failed"
_MAX_VIOLATIONS_LISTED = 5
_MAX_TEXT_CHARS = 500


def verify_node_output(
    run_id: str, key: str, spec: dict[str, Any], payload: Any
) -> None:
    """对已派发成功的节点产物执行 `verify` 声明的验证器；不通过抛 `_NodeFailure`。

    调用方（dispatch._execute_node）在 `_settle_node_success` 之前调用；未配置
    verify 立即返回。失败时本函数自己落 `workflow_node_verify_failed` 事件，
    并抛 `_NodeFailure(..., retryable=False)` 交由调用方落节点 failed。
    """
    verify = spec.get("verify")
    if verify is None:
        return
    verify_type = verify.get("type") if isinstance(verify, dict) else None
    if verify_type not in VERIFY_TYPES:
        _fail(
            run_id,
            key,
            spec,
            reason="unsupported_verify",
            message="verify.type 不在闭集内。",
        )
    if not isinstance(payload, dict):
        _fail(
            run_id,
            key,
            spec,
            reason="payload_not_object",
            message="节点产物不是对象，无法预检。",
            payload=payload,
        )
    proposed_json = payload.get("proposed_json")
    if not isinstance(proposed_json, list) or not all(
        isinstance(item, dict) for item in proposed_json
    ):
        _fail(
            run_id,
            key,
            spec,
            reason="missing_proposed_json",
            message="节点产物缺少 proposed_json（须为候选条目对象数组）。",
            payload=payload,
        )

    with db.session() as session:
        run = session.get(WorkflowRun, run_id)
        if run is None:
            raise _NodeFailure(
                _VERIFY_FAILURE_CODE, "verify_failed:运行记录不存在。", retryable=False
            )
        actor_id = run.initiated_by_user_id
        project_id = run.project_id
        binding = session.scalars(
            select(ProjectOntologyBinding)
            .where(
                ProjectOntologyBinding.project_id == project_id,
                ProjectOntologyBinding.status.in_(("active", "upgrade_pending")),
            )
            .order_by(ProjectOntologyBinding.created_at, ProjectOntologyBinding.id)
            .limit(1)
        ).first()
        binding_id = binding.id if binding is not None else None
    if not actor_id:
        raise _NodeFailure(
            _VERIFY_FAILURE_CODE, "verify_failed:运行没有发起人，无法鉴权预检。", retryable=False
        )
    if binding_id is None:
        _fail(
            run_id,
            key,
            spec,
            reason="no_active_binding",
            message="项目没有活跃的本体绑定，无法执行 dry_validate 预检。",
            payload=payload,
        )

    result: dict[str, Any] | None = None
    error_code: str | None = None
    # 跨域懒导入（纯度环闸：workflows 顶层不 import integrations）。
    from fde_api.integrations import service as integration_service

    with db.session() as session:
        actor = session.get(User, actor_id)
        if actor is None:
            raise _NodeFailure(
                _VERIFY_FAILURE_CODE,
                "verify_failed:发起人不存在，无法鉴权预检。",
                retryable=False,
            )
        try:
            result = integration_service.dry_validate_binding_candidate(
                actor=actor,
                project_id=project_id,
                binding_id=binding_id,
                payload={"proposed_json": proposed_json},
            )
        except Exception as exc:  # noqa: BLE001 —— 预检不可用一律 fail-closed，原因落事件
            error_code = str(getattr(exc, "code", None) or type(exc).__name__)[:120]

    if error_code is not None:
        _fail(
            run_id,
            key,
            spec,
            reason="service_error",
            message=f"预检调用失败：{error_code}。",
            extra={"error_code": error_code},
            payload=payload,
        )
    verdict = result.get("verdict") if isinstance(result, dict) else None
    if verdict != "pass":
        violations = result.get("violations") if isinstance(result, dict) else None
        conflicting = (
            result.get("conflicting_entities") if isinstance(result, dict) else None
        )
        _fail(
            run_id,
            key,
            spec,
            reason="verdict_not_pass",
            message=f"预检未通过：verdict={verdict!r}。",
            extra={
                "verdict": str(verdict)[:60],
                "violation_count": len(violations) if isinstance(violations, list) else 0,
                "violations": _clip(violations)[: _MAX_VIOLATIONS_LISTED]
                if isinstance(violations, list)
                else None,
                "conflicting_entity_count": len(conflicting)
                if isinstance(conflicting, list)
                else 0,
            },
            payload=payload,
        )


def _clip(value: Any) -> Any:
    """把任意 JSON 值裁剪成可安全落入事件载荷的小对象。"""
    if isinstance(value, dict):
        return {
            str(k)[:60]: _clip(v)
            for k, v in list(value.items())[: _MAX_VIOLATIONS_LISTED]
        }
    if isinstance(value, list):
        return [_clip(item) for item in value[: _MAX_VIOLATIONS_LISTED]]
    if isinstance(value, str):
        return value[: _MAX_TEXT_CHARS]
    return value


def _fail(
    run_id: str,
    key: str,
    spec: dict[str, Any],
    *,
    reason: str,
    message: str,
    extra: dict[str, Any] | None = None,
    payload: Any = None,
) -> NoReturn:
    """落 `workflow_node_verify_failed` 事件并抛不可重试的 `_NodeFailure`。"""
    changes: dict[str, Any] = {
        "workflow_run_id": run_id,
        "workflow_node_key": key,
        "ref": str(spec.get("ref") or ""),
        "verify_type": "dry_validate",
        "reason": reason,
        "message": message[:_MAX_TEXT_CHARS],
    }
    # 若节点本身已产生外呼凭据（action_id），一并留痕供人工对账（P-H3a 同口径）。
    if isinstance(payload, dict):
        changes["action_id"] = payload.get("action_id")
    if extra:
        changes.update(extra)
    with db.session() as session, session.begin():
        run = session.get(WorkflowRun, run_id)
        actor = (
            session.get(User, run.initiated_by_user_id)
            if run is not None and run.initiated_by_user_id
            else None
        )
        if run is not None and actor is not None:
            record_event(session, actor, _EVENT_NAME, run, changes)
    raise _NodeFailure(_VERIFY_FAILURE_CODE, message, retryable=False)
