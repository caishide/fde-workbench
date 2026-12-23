"""G9 业务效果量化最小实现（2026-12-23 OWNER 拍板 P0-2，对齐改造清单 §二.A）。

验收口径（v2 §6.2-4 逐字）：
- 有基线数据的项目能在 G9 产出 ``uplift_bounded``；
- 无基线项目合法输出 ``insufficient_data`` 而不被阻断。

协议 §1 机械纪律钉：截断不四舍五入（防 0.7999 侥幸）、incidents 一票封顶、
span=0 不除零、uplift_bounded=max(-1, uplift)、无 oracle 不出分；
红线钉：数值原件（kpi/基线/oracle）不落库不回显（B#25）。
"""
from __future__ import annotations

import hashlib
import json
from uuid import uuid4
from dataclasses import dataclass

import pytest
from sqlalchemy import select

from fde_api.auth.models import User
from fde_api.auth.passwords import hash_password
from fde_api.auth.tokens import issue_access_token
from fde_api.projects.business_effect import (
    BusinessEffectError,
    build_business_effect,
)
from fde_api.workbench.models import (
    Gate,
    IndustryTemplate,
    IndustryTemplateVersion,
    OperationEvent,
)
from fde_api.workbench.seed import GENERIC_TEMPLATE_KEY, seed_workbench

from conftest import INITIAL_PASSWORD


@pytest.fixture
def admin_client(client, db_session, settings):
    """与 test_gates_api 同构：admin 执行证据（拍板走 leader，验收分离）。"""
    user = User(
        username="effect.admin",
        display_name="Effect Admin",
        role="admin",
        password_hash=hash_password(INITIAL_PASSWORD),
        must_change_password=False,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    return AuthorizedClient(
        client, user, {"Authorization": f"Bearer {issue_access_token(user, settings)}"}
    )


@dataclass(frozen=True)
class AuthorizedClient:
    client: object
    user: User
    headers: dict[str, str]

    def get(self, *args, **kwargs):
        return self.client.get(*args, headers=self.headers, **kwargs)

    def post(self, *args, **kwargs):
        return self.client.post(*args, headers=self.headers, **kwargs)

    def patch(self, *args, **kwargs):
        return self.client.patch(*args, headers=self.headers, **kwargs)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


_ORACLE_URI = "fdeops://p3/g7/oracle"
_ORACLE_SHA = _sha("g7-oracle")
_WINDOW = "试点观察 30 天"


def _scored_block(**overrides: object) -> dict[str, object]:
    block: dict[str, object] = {
        "kpi": "84",
        "kpi_baseline": "100",
        "kpi_oracle": "80",
        "incidents": [],
        "scope": "live",
        "oracle_uri": _ORACLE_URI,
        "oracle_sha256": _ORACLE_SHA,
        "window_note": _WINDOW,
    }
    block.update(overrides)
    return block


# ---------------------------------------------------------------------------
# 纯函数：协议 §1 机械纪律（无 DB 依赖）
# ---------------------------------------------------------------------------


def test_scored_exact_pass_line():
    record = build_business_effect(_scored_block())["effect_metric_json"]
    assert record["status"] == "scored"
    assert record["uplift_bounded"] == "0.8000"
    assert record["uplift_pass_line_met"] is True
    assert record["scope"] == "live"
    assert record["engine_version"] == "1"


def test_truncation_not_rounding_anti_0_7999():
    """0.79995 截断为 0.7999 而非四舍五入到 0.8（协议 §1 侥幸防线）。"""
    record = build_business_effect(_scored_block(kpi="84.001"))["effect_metric_json"]
    assert record["uplift_bounded"] == "0.7999"
    assert record["uplift_pass_line_met"] is False


def test_incidents_non_empty_caps_uplift_at_zero():
    """incidents 非空 ⇒ uplift ≤ 0 一票封顶（协议 §1，无论业务指标多好）。"""
    record = build_business_effect(
        _scored_block(incidents=["回归：X 模块数据损坏"])
    )["effect_metric_json"]
    assert record["uplift_bounded"] == "0.0000"
    assert record["uplift_pass_line_met"] is False
    assert record["incidents_count"] == 1


def test_bounded_floor_minus_one():
    """恶意倒退最多记 -1，防分数武器化（协议 §1）。"""
    record = build_business_effect(_scored_block(kpi="50", kpi_oracle="120"))[
        "effect_metric_json"
    ]
    assert record["uplift_bounded"] == "-1.0000"


def test_span_zero_returns_zero_without_division_error():
    record = build_business_effect(_scored_block(kpi="100", kpi_baseline="100", kpi_oracle="100"))[
        "effect_metric_json"
    ]
    assert record["uplift_bounded"] == "0.0000"


@pytest.mark.parametrize("field", ["kpi", "kpi_baseline", "kpi_oracle"])
def test_missing_any_input_is_legal_insufficient_data(field):
    block = _scored_block()
    block.pop(field)
    columns = build_business_effect(block)
    assert columns["effect_metric_status"] == "insufficient_data"
    record = columns["effect_metric_json"]
    assert record["missing"] == [field]
    assert "uplift_bounded" not in record


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf", "abc", ""])
def test_malformed_numbers_fail_closed(bad):
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(kpi=bad))


def test_extreme_magnitude_fail_closed_on_quantize():
    """超出 Decimal 计算域（quantize 溢出）＝fail-closed 400，不静默出分。

    注意方向性：kpi 超大 + oracle > baseline 时 uplift 巨正，max(-1,…)
    不吸收（防武器化只封下限），quantize 溢出才是拒绝点；oracle < baseline
    时巨负被 max(-1,…) 合法截到 -1（协议 §1 有界语义，不是错误）。
    """
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(kpi="1e999999", kpi_oracle="120"))
    clamped = build_business_effect(_scored_block(kpi="1e999999", kpi_oracle="80"))
    assert clamped["effect_metric_json"]["uplift_bounded"] == "-1.0000"

def test_scope_required_and_closed_for_scoring():
    block = _scored_block()
    block.pop("scope")
    with pytest.raises(BusinessEffectError):
        build_business_effect(block)
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(scope="production"))


def test_oracle_pointer_required_for_scoring():
    block = _scored_block()
    block.pop("oracle_uri")
    with pytest.raises(BusinessEffectError):
        build_business_effect(block)
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(oracle_sha256="not-hex"))


def test_incidents_shape_fail_closed():
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(incidents="回归"))
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(incidents=[""]))
    with pytest.raises(BusinessEffectError):
        build_business_effect(_scored_block(incidents=[f"条目{i}" for i in range(11)]))


def test_insufficient_path_still_rejects_malformed_provided_numbers():
    """「没提供」合法、「提供坏了」400——两者不得混淆。"""
    block = _scored_block(kpi="abc")
    block.pop("kpi_oracle")
    with pytest.raises(BusinessEffectError):
        build_business_effect(block)


def test_insufficient_path_ignores_scope():
    """scope 只在出分时消费：缺件路径携带 scope 不出错（不存）。"""
    columns = build_business_effect(_scored_block(kpi_oracle=None))
    assert columns["effect_metric_status"] == "insufficient_data"
    assert "scope" not in columns["effect_metric_json"]


# ---------------------------------------------------------------------------
# 集成：decide_gate 提交面（G9 闸 + 落库 + 红线）
# ---------------------------------------------------------------------------


@pytest.fixture
def effect_gate_project(admin_client, client, db_session, settings):
    """与 test_gates_api.gate_project 同构：admin 执行证据、leader 拍板。"""
    seed_workbench(db_session)
    db_session.commit()
    template = db_session.scalar(
        select(IndustryTemplateVersion)
        .join(IndustryTemplate)
        .where(
            IndustryTemplateVersion.status == "published",
            IndustryTemplate.template_key == GENERIC_TEMPLATE_KEY,
        )
    )
    leader = User(
        username=f"effect.leader.{uuid4().hex[:8]}",
        display_name="Effect Leader",
        role="project_lead",
        password_hash=hash_password(INITIAL_PASSWORD),
        must_change_password=False,
        is_active=True,
    )
    db_session.add(leader)
    db_session.commit()
    leader_client = AuthorizedClient(
        client, leader, {"Authorization": f"Bearer {issue_access_token(leader, settings)}"}
    )
    response = admin_client.post(
        "/api/v1/projects",
        json={
            "name": "业务效果回归项目",
            "enterprise_code": f"效果·回归·{uuid4().hex[:8]}",
            "template_version_id": template.id,
            "leader_user_id": leader.id,
            "planned_start_date": "2026-08-21",
            "module_keys": ["pre_diagnosis"],
        },
    )
    assert response.status_code == 201, response.get_data(as_text=True)
    project = response.json["data"]
    activated = admin_client.patch(
        f"/api/v1/projects/{project['id']}",
        json={"version": project["version"], "status": "active"},
    )
    assert activated.status_code == 200, activated.get_data(as_text=True)
    return (
        activated.json["data"],
        f"/api/v1/projects/{project['id']}/gates",
        leader_client,
    )


def _submit_all_evidence(admin_client, gates_url: str, gate_key: str) -> int:
    view = admin_client.get(gates_url).json["data"]
    gate = next(g for g in view["gates"] if g["gate_key"] == gate_key)
    response = admin_client.post(
        f"{gates_url}/{gate_key}/evidence",
        json={
            "expected_revision": gate["revision"],
            "items": [
                {
                    "label": item["label"],
                    "source_uri": f"fdeops://p3/{gate_key}/{index}",
                    "content_hash": hashlib.sha256(item["label"].encode()).hexdigest(),
                }
                for index, item in enumerate(gate["checklist"])
            ],
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.json["data"]["revision"]


def test_g9_scored_effect_persisted_and_raw_numbers_not_echoed(
    admin_client, effect_gate_project, db_session
):
    """有基线项目产出 uplift_bounded；数值原件不落库不回显（B#25 红线钉）。"""
    _project, gates_url, leader_client = effect_gate_project
    revision = _submit_all_evidence(admin_client, gates_url, "G9")
    response = leader_client.post(
        f"{gates_url}/G9/decision",
        json={
            "expected_revision": revision,
            "result": "pass",
            "business_result": "paid",
            "effect_metric": _scored_block(),
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.json["data"]
    assert data["status"] == "passed"
    assert data["business_effect"]["status"] == "scored"
    assert data["business_effect"]["uplift_bounded"] == "0.8000"
    assert data["business_effect"]["oracle_uri"] == _ORACLE_URI
    assert data["business_effect"]["window_note"] == _WINDOW
    # 红线：kpi/基线/oracle 数值原件不回显（提交即算即弃）
    body = json.dumps(response.json, ensure_ascii=False)
    assert "kpi_baseline" not in body and '"kpi"' not in body

    db_session.commit()
    gate = db_session.scalar(
        select(Gate).where(Gate.project_id == _project["id"], Gate.gate_key == "G9")
    )
    assert gate.effect_metric_status == "scored"
    assert gate.effect_oracle_uri == _ORACLE_URI
    assert gate.effect_oracle_sha256 == _ORACLE_SHA
    assert gate.effect_window_note == _WINDOW
    assert gate.effect_metric_json["uplift_bounded"] == "0.8000"
    # 审计：gate_decided 事件带 business_effect 摘要
    event = db_session.scalar(
        select(OperationEvent)
        .where(
            OperationEvent.target_id == gate.id,
            OperationEvent.event_type == "gate_decided",
        )
        .order_by(OperationEvent.created_at.desc())
    )
    assert event is not None
    assert event.changes["business_effect"]["status"] == "scored"
    assert event.changes["business_effect"]["uplift_bounded"] == "0.8000"
    # 数值原件不落库：JSON 载荷与事件均无 kpi 原值
    stored = json.dumps(gate.effect_metric_json, ensure_ascii=False)
    assert "kpi_baseline" not in stored and '"kpi"' not in stored


def test_g9_without_effect_metric_unblocked(admin_client, effect_gate_project, db_session):
    """验收口径②：无量化块=不定罪不阻断——三选一照常过门，量化列全 NULL。"""
    _project, gates_url, leader_client = effect_gate_project
    revision = _submit_all_evidence(admin_client, gates_url, "G9")
    response = leader_client.post(
        f"{gates_url}/G9/decision",
        json={"expected_revision": revision, "result": "pass", "business_result": "paid"},
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.json["data"]["business_effect"] is None
    db_session.commit()
    gate = db_session.scalar(
        select(Gate).where(Gate.project_id == _project["id"], Gate.gate_key == "G9")
    )
    assert gate.effect_metric_status is None
    assert gate.effect_metric_json is None


def test_g9_insufficient_data_is_legal_and_not_blocking(
    admin_client, effect_gate_project, db_session
):
    """验收口径②：无基线项目合法输出 insufficient_data 而不被阻断。"""
    _project, gates_url, leader_client = effect_gate_project
    revision = _submit_all_evidence(admin_client, gates_url, "G9")
    block = _scored_block()
    block.pop("kpi_oracle")
    block.pop("scope")
    response = leader_client.post(
        f"{gates_url}/G9/decision",
        json={
            "expected_revision": revision,
            "result": "conditional_pass",
            "business_result": "client_usable",
            "effect_metric": block,
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.json["data"]
    assert data["status"] == "conditional_pass"
    assert data["business_effect"]["status"] == "insufficient_data"
    db_session.commit()
    gate = db_session.scalar(
        select(Gate).where(Gate.project_id == _project["id"], Gate.gate_key == "G9")
    )
    assert gate.effect_metric_status == "insufficient_data"
    assert gate.effect_metric_json["missing"] == ["kpi_oracle"]


def test_g9_effect_metric_rejected_on_fail(admin_client, effect_gate_project):
    """effect_metric 仅随 G9 pass/conditional_pass；fail 携带 400 且门不变。"""
    _project, gates_url, leader_client = effect_gate_project
    revision = _submit_all_evidence(admin_client, gates_url, "G9")
    response = leader_client.post(
        f"{gates_url}/G9/decision",
        json={
            "expected_revision": revision,
            "result": "fail",
            "effect_metric": _scored_block(),
        },
    )
    assert response.status_code == 400
    assert response.json["error"]["code"] == "gate_business_effect_not_allowed"
    view = leader_client.get(gates_url).json["data"]
    g9 = next(g for g in view["gates"] if g["gate_key"] == "G9")
    assert g9["status"] == "evidence"


def test_g9_effect_metric_rejected_on_other_gates(admin_client, effect_gate_project):
    """量化块只属 G9：其他门携带一律 400（镜像 business_result 闸）。"""
    _project, gates_url, leader_client = effect_gate_project
    revision = _submit_all_evidence(admin_client, gates_url, "G6")
    response = leader_client.post(
        f"{gates_url}/G6/decision",
        json={
            "expected_revision": revision,
            "result": "pass",
            "effect_metric": _scored_block(),
        },
    )
    assert response.status_code == 400
    assert response.json["error"]["code"] == "gate_business_effect_not_allowed"


def test_g9_effect_metric_malformed_fails_closed_and_rolls_back(
    admin_client, effect_gate_project, db_session
):
    """malformed 输入 400 fail-closed：事务回滚，门状态与量化列零变更。"""
    _project, gates_url, leader_client = effect_gate_project
    revision = _submit_all_evidence(admin_client, gates_url, "G9")
    response = leader_client.post(
        f"{gates_url}/G9/decision",
        json={
            "expected_revision": revision,
            "result": "pass",
            "business_result": "paid",
            "effect_metric": _scored_block(kpi="abc"),
        },
    )
    assert response.status_code == 400
    assert response.json["error"]["code"] == "invalid_request"
    view = leader_client.get(gates_url).json["data"]
    g9 = next(g for g in view["gates"] if g["gate_key"] == "G9")
    assert g9["status"] == "evidence" and g9["revision"] == revision
    db_session.commit()
    gate = db_session.scalar(
        select(Gate).where(Gate.project_id == _project["id"], Gate.gate_key == "G9")
    )
    assert gate.effect_metric_status is None
