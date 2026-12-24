"""Harness Recovery 环（P-H3a）：run 失败/取消收口时的外呼对账事件。

2026-12-21 设计建议 + 2026-12-24 决策单 D6（收窄两步，本轮只做 P-H3a）：
- run 落 failed / cancelled 终态时，扫描本 run 中**已 succeeded 且为外呼写操作**
  （`_is_external_call` —— call 节点且 api_catalog effect != read）的节点：
  它们的副作用已经发生但 run 没走到终点；
- 每节点落一条 `workflow_node_reconciliation_needed` 事件（subject = WorkflowRun），
  载荷带 workflow_run_id / workflow_node_key / ref / action_id / idempotency_key，
  供人工对账；
- 只读节点不触发；不自动写补偿（P-H3b 另批：目录 undo 映射 + 执行身份索引，
  不复用 action_executions 账本）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fde_api.auth.models import User
from fde_api.projects.events import record_event
from fde_api.workflows.constants import WorkflowRunError
from fde_api.workflows.dag_utils import _dag_nodes
from fde_api.workflows.dispatch import _is_external_call
from fde_api.workflows.models import WorkflowNodeRun, WorkflowRun
from fde_api.workflows.serialization import _version_dag

EVENT_NAME = "workflow_node_reconciliation_needed"
_EMITTABLE_RUN_STATUSES = ("failed", "cancelled")


def emit_reconciliation_needed(session: Session, run: WorkflowRun) -> None:
    """在 run 失败/取消收口事务内调用：为已成功的外呼写节点逐条落对账事件。

    幂等边界：同一 run 的失败收口只在首次置终态时调用（`_settle_run` 有终态守卫；
    cancel 有 cancelled 幂等分支）；resume 再失败属新一次收口，会再落一条，
    事件是 append-only 审计流，不去重。
    """
    if run.status not in _EMITTABLE_RUN_STATUSES:
        return
    actor = (
        session.get(User, run.initiated_by_user_id)
        if run.initiated_by_user_id
        else None
    )
    if actor is None:
        return
    try:
        dag = _version_dag(session, run)
    except WorkflowRunError:
        # 版本快照缺失时无法判定节点类型：不阻断收口（run 已落终态），仅跳过对账扫描。
        return
    specs = {str(node["key"]): node for node in _dag_nodes(dag)}
    nodes = session.scalars(
        select(WorkflowNodeRun)
        .where(
            WorkflowNodeRun.run_id == run.id,
            WorkflowNodeRun.status == "succeeded",
        )
        .order_by(WorkflowNodeRun.created_at, WorkflowNodeRun.id)
    )
    for node in nodes:
        spec = specs.get(node.node_key)
        if spec is None or not _safe_is_external_call(spec):
            continue
        output: Any = node.output_json
        action_id = output.get("action_id") if isinstance(output, dict) else None
        record_event(
            session,
            actor,
            EVENT_NAME,
            run,
            {
                "workflow_run_id": run.id,
                "workflow_node_key": node.node_key,
                "ref": str(spec.get("ref") or ""),
                "action_id": action_id,
                "idempotency_key": node.idempotency_key,
                "run_status": run.status,
                "error": run.error,
            },
        )


def _safe_is_external_call(spec: dict[str, Any]) -> bool:
    """目录键缺失时按非外呼处理（收口路径不因目录漂移崩溃）。"""
    try:
        return _is_external_call(spec)
    except KeyError:
        return False
