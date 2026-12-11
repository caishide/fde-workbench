"""B2 随包走的交付工位（FDU 对照 B2；评审 Wildcard 席②「存公式不存指针」）。

件 4 载体 ``workbench_manifest`` 的装配公式四键钉：
- sop_node_keys：sop_nodes.segment ∈ (交付段, 交付后段) − 包前段 {S3, S4}
  （16 键种子由 conftest 迁移后灌入 ⇒ 闭集断言 S5–S13 九键）；
- industry_template_refs：industry_name == required_industry ∧ status=active；
- eval_suite_refs：套件 scenario_ids_json 与该行业场景集有交集（两跳）；
- hq_card_keys：恒空（四卡 pending_owner_approval 不装配，M2 拍板）。
漂移语义＝真身现算：同一公式对同一库态确定性重建，真身漂移输出即变
（换手重建与发布冻结 hash 失配当场炸出来）。读面＝白名单对表扩项
``workbench_manifest``（routes._whitelist_payload 单点现算传入）。
"""

from __future__ import annotations

from uuid import uuid4

from fde_api.dispatch.access import serialize_package_whitelist
from fde_api.dispatch.packages import _snapshot_payload, _workbench_manifest
from fde_api.dispatch.routes import _whitelist_payload
from fde_api.simulation.models import RegressionSuite, SimulationScenario
from fde_api.workbench.models import IndustryTemplate, SopNode

from test_dispatch_p0_r3 import _context

# 种子灌入的（交付段 ∪ 交付后段）− 包前段 {S3, S4}＝S5–S13 九键；
# sorted 字典序：同前缀 S1x 数字段先于个位段。
_EXPECTED_SOP_KEYS = ["S10", "S11", "S12", "S13", "S5", "S6", "S7", "S8", "S9"]


def _industry_template(db_session, *, key: str, industry: str, status: str = "active"):
    row = IndustryTemplate(
        template_key=key, name=f"B2 {key}", industry_name=industry, status=status
    )
    db_session.add(row)
    return row


def _scenario(db_session, *, key: str, industry: str):
    row = SimulationScenario(
        scenario_key=key, name=f"B2 场景 {key}", industry=industry
    )
    db_session.add(row)
    return row


def test_manifest_sop_keys_seed_closed_set(db_session):
    """公式①：种子 16 键下交付工位＝S5–S13 九键（S3/S4 包前段排除、横切线排除）。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    manifest = _workbench_manifest(db_session, package)
    assert manifest["sop_node_keys"] == _EXPECTED_SOP_KEYS


def test_manifest_sop_formula_is_segment_driven(db_session):
    """公式①活性：不手抄键清单——新交付段节点自动入列，横切线永不入列。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    probe = f"S9X{uuid4().hex[:4]}"
    # A4 纪律：sop_nodes 每条带出处指针（source_uri NOT NULL）——探测行同款。
    db_session.add(
        SopNode(
            node_key=probe,
            name="B2 探测节点",
            segment="交付段",
            source_uri="test://b2-manifest/probe",
            content_hash="a" * 64,
        )
    )
    db_session.add(
        SopNode(
            node_key=f"S9Y{uuid4().hex[:4]}",
            name="B2 横切探测",
            segment="横切线",
            source_uri="test://b2-manifest/probe-cross",
            content_hash="b" * 64,
        )
    )
    db_session.flush()
    keys = _workbench_manifest(db_session, package)["sop_node_keys"]
    assert probe in keys
    assert keys == sorted(_EXPECTED_SOP_KEYS + [probe])


def test_manifest_industry_templates_active_only(db_session):
    """公式②：行业模板只取 required_industry 的 active 行（template_key 排序）。

    注：_context 自种一行 r3-tpl-*（制造业 active）——公式应把它一并入列，
    期望按性质断言（inactive/异行业排除＋排序），不依赖 _context 内部细节。
    """
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    active_a = _industry_template(db_session, key=f"b2-a-{uuid4().hex[:6]}", industry="制造业")
    active_b = _industry_template(db_session, key=f"b2-b-{uuid4().hex[:6]}", industry="制造业")
    _industry_template(
        db_session, key=f"b2-i-{uuid4().hex[:6]}", industry="制造业", status="inactive"
    )
    _industry_template(db_session, key=f"b2-o-{uuid4().hex[:6]}", industry="外贸出口")
    db_session.flush()
    refs = _workbench_manifest(db_session, package)["industry_template_refs"]
    assert refs == sorted(refs)
    assert active_a.template_key in refs
    assert active_b.template_key in refs
    assert not any(key.startswith("b2-i-") for key in refs)
    assert not any(key.startswith("b2-o-") for key in refs)


def test_manifest_eval_suites_two_hop(db_session):
    """公式③：套件经 scenario_ids_json 两跳挂到行业场景集——命中/异行业不命中/混合命中。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    mfg = _scenario(db_session, key=f"B2-MFG-{uuid4().hex[:4]}", industry="制造业")
    other = _scenario(db_session, key=f"B2-OTH-{uuid4().hex[:4]}", industry="外贸出口")
    db_session.flush()
    db_session.add_all(
        [
            RegressionSuite(
                name=f"b2-hit-{uuid4().hex[:6]}",
                scenario_ids_json=[mfg.id],
            ),
            RegressionSuite(
                name=f"b2-miss-{uuid4().hex[:6]}",
                scenario_ids_json=[other.id],
            ),
            RegressionSuite(
                name=f"b2-mixed-{uuid4().hex[:6]}",
                scenario_ids_json=[other.id, mfg.id],
            ),
        ]
    )
    db_session.flush()
    manifest = _workbench_manifest(db_session, package)
    refs = manifest["eval_suite_refs"]
    assert len(refs) == 2
    assert all(name.startswith(("b2-hit-", "b2-mixed-")) for name in refs)
    assert refs == sorted(refs)


def test_manifest_industry_none_yields_empty_refs(db_session):
    """公式②③：required_industry 缺失 ⇒ 模板/评测集两键空，SOP 段键不受影响。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    package.required_industry = None
    db_session.flush()
    manifest = _workbench_manifest(db_session, package)
    assert manifest["industry_template_refs"] == []
    assert manifest["eval_suite_refs"] == []
    assert manifest["sop_node_keys"] == _EXPECTED_SOP_KEYS


def test_manifest_hq_cards_pending_not_assembled(db_session):
    """公式④：岗位卡恒空——四卡 pending_owner_approval 不装配（M2 拍板）。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    assert _workbench_manifest(db_session, package)["hq_card_keys"] == []


def test_manifest_deterministic_and_modules_sorted(db_session):
    """同一库态确定性重建；行上乱序 required_modules 出清单必排序。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    package.required_modules = ["m2", "m1", "m3"]
    db_session.flush()
    first = _workbench_manifest(db_session, package)
    second = _workbench_manifest(db_session, package)
    assert first == second
    assert first["required_modules"] == ["m1", "m2", "m3"]


def test_snapshot_payload_covers_manifest(db_session):
    """hash 覆盖证明：payload 的 workbench_manifest 与公式输出同源——
    真身漂移改变 payload ⇒ 冻结 hash 失配（漂移可见性的机制链）。"""
    _admin, _fde, _project, solution, quote, package = _context(db_session)
    from datetime import datetime, timezone

    payload = _snapshot_payload(
        db_session,
        package,
        solution,
        _project,
        quote,
        published_at=datetime.now(timezone.utc),
    )
    assert payload["workbench_manifest"] == _workbench_manifest(db_session, package)


def test_whitelist_includes_workbench_manifest(db_session):
    """读面对表扩项：白名单带 workbench_manifest 且与公式输出一致。"""
    admin, fde, project, solution, _quote, package = _context(db_session)
    view = serialize_package_whitelist(
        package,
        solution=solution,
        project=project,
        workbench_manifest=_workbench_manifest(db_session, package),
    )
    assert view["workbench_manifest"] == _workbench_manifest(db_session, package)
    assert view["workbench_manifest"]["sop_node_keys"] == _EXPECTED_SOP_KEYS


def test_whitelist_payload_route_helper_wires_manifest(db_session):
    """routes._whitelist_payload 单点接线：白名单读面自动携带现算清单。"""
    admin, _fde, _project, solution, _quote, package = _context(db_session)
    view = _whitelist_payload(db_session, package)
    assert view["workbench_manifest"] == _workbench_manifest(db_session, package)
    assert view["scope_summary"] == solution.name  # 白名单原字段零回归


# ---------------------------------------------------------------------------
# 公式⑤：售前交接投影 presales_handover（衔接方案包5 P1-5）
# ---------------------------------------------------------------------------



def _extract_row(db_session, project_id: str, admin_id: str):
    """最小合法 DiscoveryExtraction 行（BusinessFact 的 FK 前置）。"""
    from fde_api.discovery.models import DiscoveryExtraction

    row = DiscoveryExtraction(
        project_id=project_id,
        created_by_user_id=admin_id,
        source_type="interview_minutes",
        source_id=__import__("uuid").uuid4().hex,
        source_sha256="a" * 64,
        status="review_required",
    )
    db_session.add(row)
    db_session.flush()
    return row


def test_manifest_contains_presales_handover_key(db_session):
    """manifest 带 presales_handover 键；外层 _snapshot_payload 键集不变。"""
    _admin, _fde, project, solution, quote, package = _context(db_session)
    manifest = _workbench_manifest(db_session, package)
    assert "presales_handover" in manifest
    handover = manifest["presales_handover"]
    assert set(handover.keys()) == {
        "intake",
        "accepted_facts",
        "accepted_requirements",
        "pending_review_count",
    }
    # 外层冻结键集不因包5 改变（评审发现 3：走 manifest 通道）
    from datetime import datetime, timezone

    payload = _snapshot_payload(
        db_session, package, solution, project, quote,
        published_at=datetime.now(timezone.utc),
    )
    assert payload["workbench_manifest"]["presales_handover"] == handover


def test_presales_handover_assembles_intake_and_facts(db_session):
    """装配语义：presurvey 九字段 + 已采纳事实（含 source_ref 回指）。"""
    from fde_api.guidance.models import PresurveyIntake
    from fde_api.discovery.models import BusinessFact

    _admin, _fde, project, _solution, _quote, package = _context(db_session)
    db_session.add(
        PresurveyIntake(
            project_id=project.id,
            industry="制造业",
            scale="100-300 人",
            region="苏州",
            interview_mode="onsite",
            interviewee_roles=["生产主管", "仓储主管"],
            customer_vision="想看到每天的库存和发货进度",
            phase_objective="三个月内上线基础看板",
            notes="客户特别强调发货准时率",
            updated_by_user_id=package.published_by_user_id or _admin.id,
        )
    )
    extraction = _extract_row(db_session, project.id, _admin.id)
    db_session.add(
        BusinessFact(
            project_id=project.id,
            extraction_id=extraction.id,
            fact_type="pain_point",
            classification="customer_stated",
            subject="发货环节",
            predicate="缺少进度可视",
            object_value={"原始表述": "不知道货到哪一步了"},
            source_ref=f"interview_minutes:{uuid4().hex[:8]}",
            source_locator={"line": 12},
            review_status="accepted",
            reviewed_by_user_id=_admin.id,
            reviewed_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        )
    )
    db_session.flush()
    handover = _workbench_manifest(db_session, package)["presales_handover"]
    assert handover["intake"]["industry"] == "制造业"
    assert handover["intake"]["customer_vision"] == "想看到每天的库存和发货进度"
    assert len(handover["accepted_facts"]) == 1
    fact = handover["accepted_facts"][0]
    assert fact["subject"] == "发货环节"
    assert fact["source_ref"].startswith("interview_minutes:")


def test_presales_handover_pending_review_count(db_session):
    """pending_review_count 只数 pending ∧ (ai_inferred|open_question)（B-5 口径）。"""
    from datetime import datetime, timezone

    from fde_api.discovery.models import BusinessFact

    _admin, _fde, project, _solution, _quote, package = _context(db_session)
    extraction = _extract_row(db_session, project.id, _admin.id)
    now = datetime.now(timezone.utc)
    # ★CHECK 交互（ck_business_facts_inference_review）：ai_inferred/
    #   open_question 行必须 needs_clarification 或已有复核人 ⇒ 「pending ∧
    #   推断类」在库内不可能存在 ⇒ 计数谓词按 B-5 口径写、实测恒 0——本测
    #   试钉住这个真值（质量读数在 CHECK 下退化为「未复核推断行 = 0 恒真」，
    #   真实待澄清数由 needs_clarification 行承载，另测）。
    db_session.add_all(
        [
            # CHECK 放行形态①：needs_clarification + ai_inferred（无复核人）
            BusinessFact(
                project_id=project.id, extraction_id=extraction.id,
                fact_type="process", classification="ai_inferred",
                subject="A", predicate="P", object_value={}, source_ref="x:1",
                source_locator={}, review_status="needs_clarification",
            ),
            # CHECK 放行形态②：needs_clarification + open_question（无复核人）
            BusinessFact(
                project_id=project.id, extraction_id=extraction.id,
                fact_type="open_question", classification="open_question",
                subject="B", predicate="P", object_value={}, source_ref="x:2",
                source_locator={}, review_status="needs_clarification",
            ),
            # pending + customer_stated（CHECK 不涉）
            BusinessFact(
                project_id=project.id, extraction_id=extraction.id,
                fact_type="role", classification="customer_stated",
                subject="C", predicate="P", object_value={}, source_ref="x:3",
                source_locator={}, review_status="pending",
            ),
            # accepted + ai_inferred（已复核）
            BusinessFact(
                project_id=project.id, extraction_id=extraction.id,
                fact_type="system", classification="ai_inferred",
                subject="D", predicate="P", object_value={}, source_ref="x:4",
                source_locator={}, review_status="accepted",
                reviewed_by_user_id=_admin.id, reviewed_at=now,
            ),
        ]
    )
    db_session.flush()
    handover = _workbench_manifest(db_session, package)["presales_handover"]
    # pending ∧ 推断类 = 0（CHECK 保证）；待澄清 2 行另行计数可见
    assert handover["pending_review_count"] == 0
    from sqlalchemy import func, select

    clarify = int(
        db_session.scalar(
            select(func.count()).select_from(BusinessFact).where(
                BusinessFact.project_id == project.id,
                BusinessFact.review_status == "needs_clarification",
            )
        )
        or 0
    )
    assert clarify == 2


def test_presales_handover_empty_project_yields_empty_shape(db_session):
    """无 intake/无事实/无需求 ⇒ 投影结构在场、值为空（不缺键）。"""
    _admin, _fde, _project, _solution, _quote, package = _context(db_session)
    handover = _workbench_manifest(db_session, package)["presales_handover"]
    assert handover["intake"] is None
    assert handover["accepted_facts"] == []
    assert handover["accepted_requirements"] == []
    assert handover["pending_review_count"] == 0


def test_presales_handover_no_personal_data(db_session):
    """隐私纪律：投影零姓名零联系方式（九字段白名单装配，不吐 user 行）。"""
    _admin, _fde, project, _solution, _quote, package = _context(db_session)
    from fde_api.guidance.models import PresurveyIntake

    db_session.add(
        PresurveyIntake(
            project_id=project.id,
            updated_by_user_id=_admin.id,
        )
    )
    db_session.flush()
    handover = _workbench_manifest(db_session, package)["presales_handover"]
    serialized = __import__("json").dumps(handover, ensure_ascii=False, default=str)
    assert _admin.username not in serialized
    assert _admin.display_name not in serialized
    assert "updated_by_user_id" not in serialized
