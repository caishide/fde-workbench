"""Harness 统一编排层 方案 A 第一批（P-H1 + P-H4）契约测试（2026-12-21 OWNER 拍板）。

拍板口径（OWNER 2026-12-21「全部按推荐实施」）：
- Q1=A：``WorkflowRun`` 做外层编排主状态机，``AgentRun`` 保持执行单元（本文件不碰 AgentRun 语义）；
- Q2=并列：两表不合并，只加编排；
- Q3=第一批 = P-H1（Planning 落库）+ P-H4（Resume 档 1 口径钉）。

P-H1：计划的唯一权威 = run 钉住的 ``(definition_id, definition_version)`` 版本快照：
- 未发布定义不能发起运行（计划先行硬路径；既有 drafted 不可跑）；
- run 详情带 ``plan`` 摘要：definition_version + 拓扑序 steps（node_key / node_type /
  depends_on / status）+ step_count；
- 定义改版并重新发布后，既有 run 的 plan 不随之变化（改计划 = 新版本 + 新 run；
  模型无法在 run 中途自改计划）；
- 运行列表行瘦身不带 ``nodes`` / ``plan``。

P-H4：resume 档 1「只重试不续跑」口径：
- 仅 failed 可恢复（waiting_approval / running / succeeded / cancelled → 409 not_resumable）；
- resume 不重新规划：definition_version 与 plan 步骤集不变，只把 failed/skipped 节点放回
  pending、已完成节点原样复用（attempt / 输出不变）；
- 非 agent 节点 attempt 归零、agent 节点保留 attempt 开新代际（既有用例
  ``test_agent_node_resume_preserves_attempt_new_generation`` 已端到端钉住，这里只钉口径不重复跑模型）；
- hops 每轮恢复 +1，到 ``MAX_RUN_HOPS`` 熔断 409 hops_exceeded；
- 档 2「检查点续跑」（取消/超时/宿主丢失续跑 + ``AgentRun.resume_session_ref`` 接线）**未做**，
  属 B3，另拍板。
"""
from __future__ import annotations

from uuid import uuid4

import pytest

from test_agents_d4_harness import make_user
from test_document_drafts_api import _persist_project
from test_workflow_definition import _dag
from test_workflow_executor import (
    _make_definition,
    _node,
    _node_map,
    _start,
)

from fde_api.workflows.constants import MAX_RUN_HOPS
from fde_api.workflows.definition_service import publish_definition, update_definition_dag
from fde_api.workflows.executor import (
    WorkflowRunError,
    get_run_detail,
    list_project_runs,
    resume_run,
)
from fde_api.workflows.models import WorkflowRun


# ---------------------------------------------------------------------------
# P-H1：计划摘要与版本钉住
# ---------------------------------------------------------------------------


def test_run_detail_exposes_plan_summary_in_topo_order(db_session, settings):
    """P-H1：run 详情带 plan 摘要（版本 + 拓扑序步骤 + 状态），列表行瘦身不带 plan。"""
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"WE{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session,
        leader,
        project,
        _node("gather", output="subjects"),
        _node("draft", ["gather"]),
        publish=True,
    )
    run, _ = _start(db_session, leader, project, definition)

    detail = get_run_detail(actor=leader, project_id=project.id, run_id=run.id)
    plan = detail["run"]["plan"]
    assert plan["definition_id"] == definition.id
    assert plan["definition_version"] == 1
    assert plan["step_count"] == 2
    assert [step["node_key"] for step in plan["steps"]] == ["gather", "draft"]
    assert [step["node_type"] for step in plan["steps"]] == ["call", "call"]
    assert plan["steps"][0]["depends_on"] == []
    assert plan["steps"][1]["depends_on"] == ["gather"]
    assert all(step["status"] == "pending" for step in plan["steps"])

    listed = list_project_runs(actor=leader, project_id=project.id)["items"][0]
    assert "nodes" not in listed and "plan" not in listed


def test_plan_snapshot_pinned_to_definition_version_after_republish(db_session, settings):
    """P-H1：定义改版再发布 → 既有 run 的 plan 不变；新 run 用新版本（模型不可中途改计划）。"""
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"WE{uuid4().hex[:4]}")
    definition = _make_definition(db_session, leader, project, _node("gather"), publish=True)
    run_v1, _ = _start(db_session, leader, project, definition)

    update_definition_dag(
        db_session,
        actor=leader,
        definition=definition,
        dag=_dag(_node("gather"), _node("draft", ["gather"])),
    )
    publish_definition(db_session, actor=leader, definition=definition)
    db_session.commit()
    assert definition.version == 2

    db_session.expire_all()
    old = get_run_detail(actor=leader, project_id=project.id, run_id=run_v1.id)["run"]
    assert old["definition_version"] == 1
    assert old["plan"]["definition_version"] == 1
    assert old["plan"]["step_count"] == 1
    assert [step["node_key"] for step in old["plan"]["steps"]] == ["gather"]

    run_v2, _ = _start(db_session, leader, project, definition)
    new = get_run_detail(actor=leader, project_id=project.id, run_id=run_v2.id)["run"]
    assert new["definition_version"] == 2
    assert new["plan"]["definition_version"] == 2
    assert [step["node_key"] for step in new["plan"]["steps"]] == ["gather", "draft"]


# ---------------------------------------------------------------------------
# P-H4：resume 档 1（只重试不续跑）口径
# ---------------------------------------------------------------------------


def test_resume_retry_only_keeps_plan_and_reuses_completed_nodes(db_session, settings):
    """P-H4 档 1：resume 只把 failed/skipped 节点放回 pending——不重新规划、已完成节点不重跑。"""
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"WE{uuid4().hex[:4]}")
    definition = _make_definition(
        db_session,
        leader,
        project,
        _node("gather", output="subjects"),
        _node("draft", ["gather"]),
        publish=True,
    )
    run, _ = _start(db_session, leader, project, definition)
    nodes = _node_map(db_session, run.id)
    nodes["gather"].status = "succeeded"
    nodes["gather"].attempt = 1
    nodes["gather"].output_json = {"http_status": 200, "result": {"items": [1]}}
    nodes["draft"].status = "failed"
    nodes["draft"].attempt = 2
    nodes["draft"].error = "transient:临时失败。"
    run.status = "failed"
    run.error = "upstream_not_succeeded"
    db_session.commit()

    before_plan = get_run_detail(actor=leader, project_id=project.id, run_id=run.id)["run"]["plan"]
    result = resume_run(actor=leader, project_id=project.id, run_id=run.id)
    db_session.expire_all()

    assert result["reset_nodes"] == 1
    resumed = db_session.get(WorkflowRun, run.id)
    assert resumed.status == "running"
    assert resumed.hops == 1
    assert resumed.definition_version == 1  # 不重新规划

    after_plan = get_run_detail(actor=leader, project_id=project.id, run_id=run.id)["run"]["plan"]
    assert after_plan["definition_version"] == before_plan["definition_version"] == 1
    assert [
        (step["node_key"], step["node_type"], step["depends_on"]) for step in after_plan["steps"]
    ] == [
        (step["node_key"], step["node_type"], step["depends_on"]) for step in before_plan["steps"]
    ]

    nodes = _node_map(db_session, run.id)
    assert nodes["gather"].status == "succeeded"
    assert nodes["gather"].attempt == 1  # 已完成节点不重跑
    assert nodes["gather"].output_json == {"http_status": 200, "result": {"items": [1]}}
    assert nodes["draft"].status == "pending"
    assert nodes["draft"].attempt == 0  # 非 agent 节点归零
    assert nodes["draft"].error is None
    assert nodes["draft"].started_at is None and nodes["draft"].finished_at is None


@pytest.mark.parametrize("status", ["waiting_approval", "running", "succeeded", "cancelled"])
def test_resume_only_allowed_for_failed_runs(db_session, settings, status):
    """P-H4 档 1：仅 failed 可恢复——等待审批请先拍板或取消，终态不可恢复。"""
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"WE{uuid4().hex[:4]}")
    definition = _make_definition(db_session, leader, project, _node("gather"), publish=True)
    run, _ = _start(db_session, leader, project, definition)
    run.status = status
    db_session.commit()

    with pytest.raises(WorkflowRunError) as raised:
        resume_run(actor=leader, project_id=project.id, run_id=run.id)
    assert raised.value.status == 409
    assert raised.value.code == "not_resumable"


def test_resume_hops_increment_and_cap_refuses(db_session, settings):
    """P-H4 档 1：hops 跨重投代际累加，到 MAX_RUN_HOPS 熔断 409 hops_exceeded。"""
    leader = make_user(db_session, "project_lead")
    project = _persist_project(db_session, leader, code=f"WE{uuid4().hex[:4]}")
    definition = _make_definition(db_session, leader, project, _node("gather"), publish=True)
    run, _ = _start(db_session, leader, project, definition)
    run.status = "failed"
    run.hops = MAX_RUN_HOPS - 1
    db_session.commit()

    resume_run(actor=leader, project_id=project.id, run_id=run.id)
    db_session.expire_all()
    resumed = db_session.get(WorkflowRun, run.id)
    assert resumed.hops == MAX_RUN_HOPS

    resumed.status = "failed"
    db_session.commit()
    with pytest.raises(WorkflowRunError) as raised:
        resume_run(actor=leader, project_id=project.id, run_id=run.id)
    assert raised.value.status == 409
    assert raised.value.code == "hops_exceeded"
