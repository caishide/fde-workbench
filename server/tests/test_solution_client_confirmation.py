"""方案客户确认三要素与 create_package 客户确认闸（衔接方案 §11.12 决策 4A）。

覆盖面：

- 写面 ``POST /solutions/<id>/client-confirmation``：can_manage + 密码确认
  （复用 auth/confirm 单点 + CR-047 限流）；三要素成套；依据成对；
  首次后锁存（409 already_confirmed）；录人＝actor（拍板人 ≠ 执行人）；
- 派单闸 ``create_package``：方案未确认 409 client_confirmation_required
  （fail-closed）；确认后放行；存量发布链不受影响（闸只在 create 生效）；
- 快照冻结：``client_confirmation`` 摘要键随发布快照进 hash（依据不进）；
- 读面摘要：serialize_solution 吐 client_confirmation 六键（依据只吐在场）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from conftest import INITIAL_PASSWORD
from fde_api.auth.models import User
from fde_api.auth.passwords import hash_password
from fde_api.auth.tokens import issue_access_token
from fde_api.dispatch.packages import compute_snapshot_hash, create_package, publish_package
from fde_api.solutions.models import ProjectSolution
from fde_api.workbench.models import (
    IndustryTemplate,
    IndustryTemplateVersion,
    Project,
    Quote,
)
from sqlalchemy.orm import Session

UTC = timezone.utc


def _user(username: str, role: str = "admin") -> User:
    return User(
        username=f"{username}.{uuid4().hex[:8]}",
        display_name=username,
        role=role,
        password_hash=hash_password(INITIAL_PASSWORD),
        must_change_password=False,
        is_active=True,
    )


def _make_project(db_session: Session, leader: User) -> Project:
    db_session.add(leader)
    template = IndustryTemplate(
        template_key=f"cc-tpl-{uuid4().hex[:8]}",
        name="cc 模板",
        industry_name="制造业",
    )
    version = IndustryTemplateVersion(
        template=template,
        name="cc 模板 v1",
        industry_name="制造业",
        version_number=1,
        status="published",
    )
    project = Project(
        project_code=f"CC-{uuid4().hex[:6].upper()}",
        name="cc 客户确认项目",
        enterprise_code=f"cc 企业·制造·苏州",
        business_line="FDE_DISPATCH",
        planned_start_date=date(2026, 12, 1),
        planned_end_date=date(2027, 1, 31),
        leader_user_id=leader.id,
        source_template_version=version,
        template_snapshot={"industry_name": "制造业", "modules": []},
    )
    db_session.add_all([template, version, project])
    db_session.flush()
    return project


def _make_solution(db_session: Session, project: Project, owner: User) -> ProjectSolution:
    solution = ProjectSolution(
        project_id=project.id,
        name="cc 交付方案",
        design_markdown="# 设计",
        deliverables="交付物 A/B",
        acceptance_criteria="验收口径",
        data_systems="ERP",
        schedule="远程交付",
        risks_dependencies="无",
        owner_user_id=owner.id,
    )
    db_session.add(solution)
    db_session.flush()
    return solution


def _make_quote(db_session: Session, project: Project) -> Quote:
    quote = Quote(
        project_id=project.id,
        quote_key=f"Q-{uuid4().hex[:8]}",
        status="finalized",
        tier="standard",
        ideal_hours=Decimal("100"),
        realistic_hours=Decimal("100"),
        integration_factor=Decimal("1.00"),
        data_factor=Decimal("1.00"),
        compliance_factor=Decimal("1.00"),
        buffer_factor=Decimal("1.00"),
        hourly_rate=150,
        cash_cost=100000,
        margin_factor=Decimal("1.40"),
        b_layer_score=5,
        b_layer_factor=Decimal("1.00"),
        anchor_mode="steady",
        labor_cost=Decimal("100000"),
        total_cost=Decimal("100000"),
        formula_price=Decimal("200000"),
        anchor_low=200000,
        anchor_high=300000,
        branch="A",
        final_amount=Decimal("20000"),
        field_claims={"final_amount": "measured"},
    )
    db_session.add(quote)
    db_session.flush()
    return quote


def _confirm_payload(
    *,
    password: str | None = INITIAL_PASSWORD,
    version: int = 1,
    **overrides: object,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "version": version,
        "confirm_password": password,
        "client_confirmed_by": "客户方总经理",
        "client_confirmed_at": "2026-12-11T10:30:00+08:00",
        "client_confirmation_method": "meeting",
    }
    payload.update(overrides)
    return payload


@pytest.fixture()
def cc_context(client, db_session, settings):
    admin = _user("cc.admin")
    manager = _user("cc.lead", role="project_lead")
    outsider = _user("cc.outsider", role="fde_engineer")
    project = _make_project(db_session, leader=admin)
    db_session.add(manager)
    db_session.flush()
    solution = _make_solution(db_session, project, admin)
    db_session.commit()
    return {
        "admin": admin,
        "manager": manager,
        "outsider": outsider,
        "project": project,
        "solution": solution,
        "settings": settings,
        "db_session": db_session,
    }


def _headers(user: User, settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_access_token(user, settings)}"}


def _confirm(client, cc_context, user: User, payload: dict[str, object]):
    return client.post(
        f"/api/v1/projects/{cc_context['project'].id}/solutions/"
        f"{cc_context['solution'].id}/client-confirmation",
        json=payload,
        headers=_headers(user, cc_context["settings"]),
    )


# ── 写面 ──────────────────────────────────────────────────────────────


def test_confirm_records_triple_and_records_actor(client, cc_context):
    """can_manage 用户密码确认后录入三要素；录人＝actor（请求体不可指定）。"""
    resp = _confirm(client, cc_context, cc_context["admin"], _confirm_payload())
    assert resp.status_code == 201, resp.get_json()
    body = resp.get_json()["data"]
    conf = body["client_confirmation"]
    assert conf["confirmed"] is True
    assert conf["client_confirmed_by"] == "客户方总经理"
    assert conf["client_confirmation_method"] == "meeting"
    assert conf["client_confirmed_at"].startswith("2026-12-11T02:30:00")  # UTC 化
    assert conf["recorded_by_user_id"] == cc_context["admin"].id
    assert conf["has_evidence"] is False
    assert body["version"] == 2  # 确认 bump 方案版本


def test_confirm_requires_manage_role(client, cc_context):
    """无 can_manage（非项目成员）不可录（401 未入项目/403 无权均属拒绝面）。"""
    resp = _confirm(client, cc_context, cc_context["outsider"], _confirm_payload())
    assert resp.status_code in (401, 403)


def test_confirm_requires_password(client, cc_context):
    """缺密码/错密码 4xx，且错密码计入 CR-047 限流计数。"""
    resp = _confirm(
        client, cc_context, cc_context["admin"], _confirm_payload(password=None)
    )
    assert resp.status_code == 400
    resp = _confirm(
        client, cc_context, cc_context["admin"], _confirm_payload(password="wrong-pass")
    )
    assert resp.status_code == 403


def test_confirm_rejects_partial_triple(client, cc_context):
    """三要素缺一即 400（半套事实不可判）。"""
    admin = cc_context["admin"]
    for missing in ("client_confirmed_by", "client_confirmed_at", "client_confirmation_method"):
        payload = _confirm_payload()
        payload.pop(missing)
        resp = _confirm(client, cc_context, admin, payload)
        assert resp.status_code == 400, missing


def test_confirm_rejects_bad_method_and_naive_time(client, cc_context):
    """方式闭集外 400；无时区时刻 400。"""
    admin = cc_context["admin"]
    resp = _confirm(
        client, cc_context, admin, _confirm_payload(client_confirmation_method="email")
    )
    assert resp.status_code == 400
    resp = _confirm(
        client,
        cc_context,
        admin,
        _confirm_payload(client_confirmed_at="2026-12-11T10:30:00"),
    )
    assert resp.status_code == 400


def test_confirm_rejects_unpaired_evidence(client, cc_context):
    """依据 uri/sha256 必须成对；sha256 非 64 位十六进制 400。"""
    admin = cc_context["admin"]
    resp = _confirm(
        client,
        cc_context,
        admin,
        _confirm_payload(client_confirmation_evidence_uri="file://x.pdf"),
    )
    assert resp.status_code == 400
    resp = _confirm(
        client,
        cc_context,
        admin,
        _confirm_payload(
            client_confirmation_evidence_uri="file://x.pdf",
            client_confirmation_evidence_sha256="abc",
        ),
    )
    assert resp.status_code == 400


def test_confirm_locks_after_first(client, cc_context):
    """首次后锁存：再确认 409 already_confirmed（不提供就地改写）。"""
    assert _confirm(client, cc_context, cc_context["admin"], _confirm_payload()).status_code == 201
    resp = _confirm(
        client,
        cc_context,
        cc_context["admin"],
        _confirm_payload(version=2, client_confirmed_by="另一位"),
    )
    assert resp.status_code == 409
    assert resp.get_json()["error"]["code"] == "already_confirmed"


# ── 派单闸 ────────────────────────────────────────────────────────────


def test_create_package_blocked_without_confirmation(db_session):
    """未确认方案建包 409 client_confirmation_required（fail-closed）。"""
    admin = _user("cc2.admin")
    project = _make_project(db_session, leader=admin)
    solution = _make_solution(db_session, project, admin)
    quote = _make_quote(db_session, project)
    with pytest.raises(Exception) as exc_info:
        create_package(db_session, actor=admin, solution_id=solution.id, quote_id=quote.id)
    error = exc_info.value
    assert getattr(error, "code", "") == "client_confirmation_required"
    assert getattr(error, "status", 0) == 409


def test_create_package_passes_after_confirmation(db_session):
    """确认后建包放行；package 携带 solution 身份照常落 draft。"""
    admin = _user("cc3.admin")
    project = _make_project(db_session, leader=admin)
    solution = _make_solution(db_session, project, admin)
    quote = _make_quote(db_session, project)
    solution.client_confirmed_by = "客户方总经理"
    solution.client_confirmed_at = datetime(2026, 12, 11, 2, 30, tzinfo=UTC)
    solution.client_confirmation_method = "meeting"
    package = create_package(
        db_session, actor=admin, solution_id=solution.id, quote_id=quote.id
    )
    assert package.dispatch_status == "draft"
    assert package.solution_id == solution.id


def test_confirmation_gate_only_at_create(db_session):
    """闸只在 create 生效：直接迁移既有包状态不回溯校验（存量零影响）。"""
    from fde_api.dispatch.packages import transition_package

    admin = _user("cc4.admin")
    project = _make_project(db_session, leader=admin)
    solution = _make_solution(db_session, project, admin)
    quote = _make_quote(db_session, project)
    solution.client_confirmed_by = "客户方总经理"
    solution.client_confirmed_at = datetime(2026, 12, 11, 2, 30, tzinfo=UTC)
    solution.client_confirmation_method = "meeting"
    package = create_package(
        db_session, actor=admin, solution_id=solution.id, quote_id=quote.id
    )
    # 建包后人为清掉确认（模拟「确认后被抹」的历史态）：先 publish 到
    # published（withdraw 的合法来源），再验证迁移不回溯校验确认列
    publish_package(db_session, actor=admin, package_id=package.id)
    solution.client_confirmed_by = None
    moved = transition_package(db_session, actor=admin, package_id=package.id, action="withdraw")
    assert moved.dispatch_status == "withdrawn"


# ── 快照冻结 ──────────────────────────────────────────────────────────


def test_snapshot_carries_confirmation_summary(db_session):
    """发布快照携 client_confirmation 摘要；确认缺席/在场改变 hash。"""
    admin = _user("cc5.admin")
    project = _make_project(db_session, leader=admin)
    solution = _make_solution(db_session, project, admin)
    quote = _make_quote(db_session, project)
    solution.client_confirmed_by = "客户方总经理"
    solution.client_confirmed_at = datetime(2026, 12, 11, 2, 30, tzinfo=UTC)
    solution.client_confirmation_method = "meeting"
    package = create_package(
        db_session, actor=admin, solution_id=solution.id, quote_id=quote.id
    )
    publish_package(db_session, actor=admin, package_id=package.id)
    db_session.flush()
    assert package.snapshot_hash  # 快照 hash 已冻结在行上
    # 摘要键参与 hash：确认事实被抹后重建 payload hash 必失配（换手炸出）
    from fde_api.dispatch.packages import _snapshot_payload

    frozen = _snapshot_payload(
        db_session,
        package,
        solution,
        project,
        quote,
        published_at=datetime.now(UTC),
    )
    assert frozen["client_confirmation"]["confirmed"] is True
    assert frozen["client_confirmation"]["client_confirmed_by"] == "客户方总经理"
    assert "client_confirmation_evidence_uri" not in frozen["client_confirmation"]
    solution.client_confirmed_by = "另一个人"
    altered = _snapshot_payload(
        db_session,
        package,
        solution,
        project,
        quote,
        published_at=datetime.now(UTC),
    )
    assert compute_snapshot_hash(frozen) != compute_snapshot_hash(altered)


# ── 读面摘要 ──────────────────────────────────────────────────────────


def test_serialize_solution_confirmation_summary(client, cc_context):
    """未确认 confirmed=False；确认后读面吐六键、依据只吐在场布尔。"""
    from fde_api.solutions.service import serialize_solution

    admin = cc_context["admin"]
    solution = cc_context["solution"]
    data = serialize_solution(solution)
    assert data["client_confirmation"]["confirmed"] is False
    assert _confirm(client, cc_context, admin, _confirm_payload()).status_code == 201
    # 写面走独立事务已提交；同一 session 内重读拿最新行
    cc_context["db_session"].refresh(solution)
    data = serialize_solution(solution)
    conf = data["client_confirmation"]
    assert conf["confirmed"] is True
    assert set(conf) == {
        "confirmed",
        "client_confirmed_by",
        "client_confirmed_at",
        "client_confirmation_method",
        "recorded_by_user_id",
        "has_evidence",
    }
