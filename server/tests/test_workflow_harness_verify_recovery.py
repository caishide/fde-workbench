"""P-H2 Harness Verification 环 + P-H3a Recovery 对账事件（2026-12-24 决策单 D5/D6 已批准）。

覆盖条款：
- P-H2：节点字段 ``verify``（闭集 ``{"type": "dry_validate"}``）——定义期白名单/形状/
  未知 type/多余字段/ human_approval 拒绝（DagIssue → 422 dag_invalid）；运行期在
  ``_settle_node_success`` 之前执行，未通过 → 节点 failed、事件
  ``workflow_node_verify_failed``、下游 skipped、不消耗 max_retries（attempt 仍为 1）；
  未配置 verify 的节点行为不变。
- P-H3a：run 收口为 failed/cancelled 时，对已 succeeded 且 write 类外呼（call 且
  effect != read）的节点落 ``workflow_node_reconciliation_needed`` 事件并保留 action_id
  供人工对账；读节点不触发；不自动写任何补偿（不建 ActionExecution 行）。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from test_agents_d4_harness import make_user
from test_document_drafts_api import _persist_project
from test_workflow_executor import (
    READ_REF,
    WRITE_REF,
    _make_definition,
    _node,
    _node_map,
    _start,
    _zero_backoff,
)
from test_workflow_executor_adversarial import _force_node_state
from test_workflow_run_ontology_snapshot import _make_binding

from fde_api.action_execution.models import ActionExecution
from fde_api.control.service import ControlServiceError
from fde_api.integrations import service as integration_service
from fde_api.integrations.service import BindingError
from fde_api.workbench.models import OperationEvent
from fde_api.workflows.definition_service import validate_dag
from fde_api.workflows.executor import cancel_run, run_workflow_run
from fde_api.workflows.models import WorkflowRun

VERIFY = {"type": "dry_validate"}
PROPOSED = [
    {
        "op": "create",
        "entity_type": "object_types",
        "entity_key": "customer",
        "payload": {"display_name": "客户"},
    }
]


def _events(db_session: Session, run_id: str) -> list[OperationEvent]:
    return list(
        db_session.scalars(
            select(OperationEvent)
            .where(
                OperationEvent.target_type == "workflow_run",
                OperationEvent.target_id == run_id,
            )
            .order_by(OperationEvent.created_at, OperationEvent.id)
        ).all()
    )


def _run_status(db_session: Session, run_id: str) -> str:
    run = db_session.get(WorkflowRun, run_id)
    assert run is not None
    return run.status


def _event_types(db_session: Session, run_id: str) -> list[str]:
    return [event.event_type for event in _events(db_session, run_id)]


def _validation_for(node: dict[str, Any]):
    return validate_dag(
        {"nodes": [node]},
        call_refs={READ_REF},
        skill_refs=(),
        agent_refs=(),
    )


def _error_codes(validation) -> list[str]:
    return [issue.code for issue in validation.errors]


# ---------------------------------------------------------------------------
# P-H2 定义期校验
# ---------------------------------------------------------------------------


def test_validate_dag_accepts_verify_dry_validate() -> None:
    validation = _validation_for({"key": "draft", "type": "call", "ref": READ_REF, "verify": VERIFY})
    assert validation.ok, validation.errors


def test_validate_dag_rejects_unknown_verify_type() -> None:
    validation = _validation_for(
        {"key": "draft", "type": "call", "ref": READ_REF, "verify": {"type": "json_schema"}}
    )
    assert not validation.ok
    assert "unsupported_verify_type" in _error_codes(validation)


@pytest.mark.parametrize(
    "bad_verify",
    ["dry_validate", {}, {"type": "dry_validate", "strict": True}, {"type": 123}],
)
def test_validate_dag_rejects_invalid_verify_shape(bad_verify: Any) -> None:
    validation = _validation_for(
        {"key": "draft", "type": "call", "ref": READ_REF, "verify": bad_verify}
    )
    assert not validation.ok
    assert "invalid_verify" in _error_codes(validation)


def test_validate_dag_rejects_verify_on_human_approval() -> None:
    validation = _validation_for(
        {
            "key": "gate",
            "type": "human_approval",
            "capability": "project.read",
            "expires_minutes": 60,
            "verify": VERIFY,
        }
    )
    assert not validation.ok
    assert "verify_not_supported_for_node_type" in _error_codes(validation)


def test_create_definition_rejects_unknown_verify_type_with_422(db_session: Session) -> None:
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VF{uuid4().hex[:4]}")
    with pytest.raises(Exception) as excinfo:
        _make_definition(
            db_session,
            leader,
            project,
            _node("draft", verify={"type": "json_schema"}, publish=False),
        )
    error = excinfo.value
    assert getattr(error, "status", None) == 422
    assert getattr(error, "code", None) == "dag_invalid"


# ---------------------------------------------------------------------------
# P-H2 运行期验证
# ---------------------------------------------------------------------------


def _install_verify_api(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[dict[str, Any]],
    *,
    payload: dict[str, Any] | None = None,
    fail_call: int | None = None,
) -> None:
    """假 execute_api：记录调用；可让第 N 次调用抛 500（可重试失败）。"""

    def fake_execute_api(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        if fail_call is not None and len(calls) == fail_call:
            raise ControlServiceError("upstream_error", "外部服务失败。", 500)
        if payload is not None:
            return dict(payload)
        if kwargs["operation"] == WRITE_REF:
            return {
                "http_status": 200,
                "result": {"items": [1, 2, 3]},
                "action_id": f"act-{uuid4().hex[:8]}",
            }
        return {"http_status": 200, "result": {"items": [1, 2, 3]}}

    monkeypatch.setattr("fde_api.control.api_actions.execute_api", fake_execute_api)


def _install_dry_validate(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[dict[str, Any]],
    *,
    response: dict[str, Any] | None = None,
    error: Exception | None = None,
) -> None:
    def fake_dry_validate(*, actor, project_id, binding_id, payload):
        calls.append(
            {
                "actor_id": actor.id,
                "project_id": project_id,
                "binding_id": binding_id,
                "payload": payload,
            }
        )
        if error is not None:
            raise error
        return response or {"verdict": "pass", "violations": [], "conflicting_entities": []}

    monkeypatch.setattr(integration_service, "dry_validate_binding_candidate", fake_dry_validate)


def _payload_with_proposed() -> dict[str, Any]:
    return {
        "http_status": 200,
        "result": {"items": [1, 2, 3]},
        "proposed_json": PROPOSED,
    }


def test_verify_pass_lets_node_succeed_and_downstream_run(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VP{uuid4().hex[:4]}")
    binding = _make_binding(db_session, leader, project, version="1.0.0")
    definition = _make_definition(
        db_session,
        leader,
        project,
        _node("draft", verify=VERIFY, output="draft"),
        _node("publish", ("draft",), ref=WRITE_REF, output="publish"),
        publish=True,
    )
    api_calls: list[dict[str, Any]] = []
    dv_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls, payload=None)
    _install_dry_validate(monkeypatch, dv_calls)

    # 仅 draft 节点需要带 proposed_json；用按操作区分的假实现。
    def fake_execute_api(**kwargs: Any) -> dict[str, Any]:
        api_calls.append(kwargs)
        if kwargs["operation"] == READ_REF:
            return _payload_with_proposed()
        return {"http_status": 200, "result": {"items": [1, 2, 3]}, "action_id": "act-1"}

    monkeypatch.setattr("fde_api.control.api_actions.execute_api", fake_execute_api)

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    nodes = _node_map(db_session, run.id)
    assert nodes["draft"].status == "succeeded"
    assert nodes["publish"].status == "succeeded"
    assert _run_status(db_session, run.id) == "succeeded"
    assert len(dv_calls) == 1
    assert dv_calls[0]["actor_id"] == leader.id
    assert dv_calls[0]["project_id"] == project.id
    assert dv_calls[0]["binding_id"] == binding.id
    assert dv_calls[0]["payload"] == {"proposed_json": PROPOSED}
    assert "workflow_node_verify_failed" not in _event_types(db_session, run.id)


def test_verify_verdict_not_pass_fails_node_without_consuming_retries(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VV{uuid4().hex[:4]}")
    _make_binding(db_session, leader, project, version="1.0.0")
    definition = _make_definition(
        db_session,
        leader,
        project,
        _node("draft", ref=READ_REF, max_retries=2, verify=VERIFY, output="draft"),
        _node("publish", ("draft",), ref=READ_REF, output="publish"),
        publish=True,
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls, payload=_payload_with_proposed())
    dv_calls: list[dict[str, Any]] = []
    _install_dry_validate(
        monkeypatch,
        dv_calls,
        response={
            "verdict": "violations",
            "violations": [{"code": "V1", "message": "缺字段"}],
            "conflicting_entities": [],
        },
    )

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    nodes = _node_map(db_session, run.id)
    assert nodes["draft"].status == "failed"
    assert nodes["draft"].attempt == 1
    assert nodes["publish"].status == "skipped"
    assert _run_status(db_session, run.id) == "failed"
    assert len(api_calls) == 1, "verify 失败不得重试或再次派发 call"
    assert len(dv_calls) == 1
    events = [e for e in _events(db_session, run.id) if e.event_type == "workflow_node_verify_failed"]
    assert len(events) == 1
    changes = events[0].changes
    assert changes["workflow_node_key"] == "draft"
    assert changes["verify_type"] == "dry_validate"
    assert changes["reason"] == "verdict_not_pass"
    assert changes["verdict"] == "violations"
    assert changes["violation_count"] == 1


def test_verify_missing_proposed_json_fails_closed(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VM{uuid4().hex[:4]}")
    _make_binding(db_session, leader, project, version="1.0.0")
    definition = _make_definition(
        db_session, leader, project, _node("draft", verify=VERIFY), publish=True
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls, payload={"http_status": 200, "result": {}})
    dv_calls: list[dict[str, Any]] = []
    _install_dry_validate(monkeypatch, dv_calls)

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    assert _node_map(db_session, run.id)["draft"].status == "failed"
    assert _run_status(db_session, run.id) == "failed"
    assert len(dv_calls) == 0, "缺少 proposed_json 时不得调用预检"
    events = [e for e in _events(db_session, run.id) if e.event_type == "workflow_node_verify_failed"]
    assert len(events) == 1
    assert events[0].changes["reason"] == "missing_proposed_json"


def test_verify_without_active_binding_fails_closed(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VB{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session, leader, project, _node("draft", verify=VERIFY), publish=True
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls, payload=_payload_with_proposed())
    dv_calls: list[dict[str, Any]] = []
    _install_dry_validate(monkeypatch, dv_calls)

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    assert _node_map(db_session, run.id)["draft"].status == "failed"
    assert len(dv_calls) == 0
    events = [e for e in _events(db_session, run.id) if e.event_type == "workflow_node_verify_failed"]
    assert len(events) == 1
    assert events[0].changes["reason"] == "no_active_binding"


def test_verify_service_error_fails_closed_with_code(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VE{uuid4().hex[:4]}")
    _make_binding(db_session, leader, project, version="1.0.0")
    definition = _make_definition(
        db_session, leader, project, _node("draft", verify=VERIFY), publish=True
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls, payload=_payload_with_proposed())
    dv_calls: list[dict[str, Any]] = []
    _install_dry_validate(
        monkeypatch,
        dv_calls,
        error=BindingError("ontology unavailable", status=503, code="ontology_unavailable"),
    )

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    assert _node_map(db_session, run.id)["draft"].status == "failed"
    events = [e for e in _events(db_session, run.id) if e.event_type == "workflow_node_verify_failed"]
    assert len(events) == 1
    assert events[0].changes["reason"] == "service_error"
    assert events[0].changes["error_code"] == "ontology_unavailable"


def test_node_without_verify_keeps_existing_behavior(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"VN{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session, leader, project, _node("draft", ref=READ_REF), publish=True
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls)
    dv_calls: list[dict[str, Any]] = []
    _install_dry_validate(monkeypatch, dv_calls)

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    assert _node_map(db_session, run.id)["draft"].status == "succeeded"
    assert _run_status(db_session, run.id) == "succeeded"
    assert len(dv_calls) == 0


# ---------------------------------------------------------------------------
# P-H3a 对账事件
# ---------------------------------------------------------------------------


def test_failed_run_emits_reconciliation_needed_for_succeeded_write_call_only(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"RC{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session,
        leader,
        project,
        _node("gather", ref=READ_REF),
        _node("ship", ("gather",), ref=WRITE_REF),
        _node("deliver", ("ship",), ref=READ_REF, max_retries=0),
        publish=True,
    )
    api_calls: list[dict[str, Any]] = []

    def fake_execute_api(**kwargs: Any) -> dict[str, Any]:
        api_calls.append(kwargs)
        if len(api_calls) == 3:
            raise ControlServiceError("upstream_error", "外部服务失败。", 500)
        if kwargs["operation"] == WRITE_REF:
            return {"http_status": 200, "result": {"ok": True}, "action_id": "act-ship-1"}
        return {"http_status": 200, "result": {"items": [1, 2, 3]}}

    monkeypatch.setattr("fde_api.control.api_actions.execute_api", fake_execute_api)

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    nodes = _node_map(db_session, run.id)
    assert nodes["gather"].status == "succeeded"
    assert nodes["ship"].status == "succeeded"
    assert nodes["deliver"].status == "failed"
    assert _run_status(db_session, run.id) == "failed"

    events = _events(db_session, run.id)
    types = [event.event_type for event in events]
    assert "workflow_run_failed" in types
    recon = [event for event in events if event.event_type == "workflow_node_reconciliation_needed"]
    assert len(recon) == 1, "仅 write 类外呼已成功节点触发对账事件（读节点不触发）"
    changes = recon[0].changes
    assert changes["workflow_run_id"] == run.id
    assert changes["workflow_node_key"] == "ship"
    assert changes["ref"] == WRITE_REF
    assert changes["action_id"] == "act-ship-1"
    assert changes["idempotency_key"] == nodes["ship"].idempotency_key
    assert changes["run_status"] == "failed"
    assert "error" in changes
    assert db_session.scalars(select(ActionExecution)).all() == [], "P-H3a 不自动写补偿"


def test_cancelled_run_emits_reconciliation_needed_once_for_succeeded_write_call(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"RX{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session, leader, project, _node("ship", ref=WRITE_REF), publish=True
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls)

    run, created = _start(db_session, leader, project, definition)
    assert created
    _force_node_state(
        db_session,
        run.id,
        "ship",
        status="succeeded",
        output_json={"http_status": 200, "result": {"ok": True}, "action_id": "act-ship-2"},
        idempotency_key="idem-ship-2",
    )

    first = cancel_run(actor=leader, project_id=project.id, run_id=run.id)
    assert first["cancelled"] is True
    db_session.expire_all()
    recon = [
        e
        for e in _events(db_session, run.id)
        if e.event_type == "workflow_node_reconciliation_needed"
    ]
    assert len(recon) == 1
    changes = recon[0].changes
    assert changes["workflow_node_key"] == "ship"
    assert changes["action_id"] == "act-ship-2"
    assert changes["idempotency_key"] == "idem-ship-2"
    assert changes["run_status"] == "cancelled"

    second = cancel_run(actor=leader, project_id=project.id, run_id=run.id)
    assert second["cancelled"] is False
    db_session.expire_all()
    recon_again = [
        e
        for e in _events(db_session, run.id)
        if e.event_type == "workflow_node_reconciliation_needed"
    ]
    assert len(recon_again) == 1, "重复取消幂等，不得重复落对账事件"


def test_failed_run_with_only_read_nodes_emits_no_reconciliation_event(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, settings
) -> None:
    _zero_backoff(monkeypatch)
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"RR{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session,
        leader,
        project,
        _node("peek", ref=READ_REF),
        _node("probe", ("peek",), ref=READ_REF, max_retries=0),
        publish=True,
    )
    api_calls: list[dict[str, Any]] = []
    _install_verify_api(monkeypatch, api_calls, fail_call=2)

    run, created = _start(db_session, leader, project, definition)
    assert created
    run_workflow_run(run.id)
    db_session.expire_all()
    assert _run_status(db_session, run.id) == "failed"
    assert "workflow_node_reconciliation_needed" not in _event_types(db_session, run.id)
