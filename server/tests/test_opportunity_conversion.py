"""商业商机 → 派单项目转化服务测试（衔接方案 §11.12 决策 3A）。

覆盖：状态机闸（只接受 attribution_confirmed / 售前未落库 / 幂等反查）、
转化副作用（售前责任人落库 + subject_key=opp_<id> 调研对象 + viewer 成员
+ 录入卡初稿 + 商机 note 指针回写）、指针形状（_STABLE_KEY 兼容）。
"""

from __future__ import annotations

import re
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import select

from conftest import INITIAL_PASSWORD


def _make_user(db_session, *, role="admin"):
    from fde_api.auth.models import User
    from fde_api.auth.passwords import hash_password

    user = User(
        username=f"conv.{role}.{uuid4().hex[:8]}",
        display_name=role,
        role=role,
        password_hash=hash_password(INITIAL_PASSWORD),
        registration_state="active",
        must_change_password=False,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _confirmed_opportunity(db_session, *, owner, admin):
    """造一行 attribution_confirmed 商机（归属三戳成套，模型 CHECK 要求）。"""
    from datetime import datetime, timezone

    from fde_api.commercial.models import CommercialOpportunity

    row = CommercialOpportunity(
        enterprise_code=f"ENT·上海·{uuid4().hex[:6]}",
        title=f"商机转化测试-{uuid4().hex[:6]}",
        note="测试报备",
        status="attribution_confirmed",
        reported_by_user_id=owner.id,
        reported_at=datetime.now(timezone.utc),
        source_uri="https://evidence.local/opp",
        content_hash="a" * 64,
        enterprise_confirmed_by_user_id=admin.id,
        enterprise_confirmed_at=datetime.now(timezone.utc),
        enterprise_confirmation_uri="https://evidence.local/confirm",
        enterprise_confirmation_hash="b" * 64,
        attribution_owner_user_id=owner.id,
        attribution_confirmed_by_user_id=admin.id,
        attribution_confirmed_at=datetime.now(timezone.utc),
        attribution_uri="https://evidence.local/attr",
        attribution_hash="c" * 64,
    )
    db_session.add(row)
    db_session.commit()
    return row


def test_subject_key_shape(db_session):
    from fde_api.commercial.conversion_service import opportunity_subject_key

    key = opportunity_subject_key(uuid4().hex)
    assert re.fullmatch(r"^[a-z][a-z0-9_]*$", key)
    assert len(key) <= 100
    assert key.startswith("opp_")


def test_convert_rejects_non_confirmed_state(db_session):
    from fde_api.commercial.conversion_service import (
        ConversionServiceError,
        convert_opportunity_to_project,
    )
    from datetime import datetime, timezone

    from fde_api.commercial.models import CommercialOpportunity

    admin = _make_user(db_session)
    owner = _make_user(db_session, role="viewer")
    row = CommercialOpportunity(
        enterprise_code=f"ENT·上海·{uuid4().hex[:6]}",
        title="未确权商机",
        status="submitted",
        reported_by_user_id=owner.id,
        reported_at=datetime.now(timezone.utc),
        source_uri="https://evidence.local/opp",
        content_hash="a" * 64,
    )
    db_session.add(row)
    db_session.commit()
    with pytest.raises(ConversionServiceError) as exc:
        convert_opportunity_to_project(
            actor=admin,
            opportunity_id=row.id,
            confirm_password=INITIAL_PASSWORD,
        )
    assert exc.value.code == "opportunity_not_convertible"


def test_convert_full_chain(db_session, app):
    """全链：项目 + 售前责任人 + 调研对象 + viewer 成员 + 录入卡 + note 回写。"""
    from fde_api.commercial.conversion_service import (
        convert_opportunity_to_project,
        find_subject_for_opportunity,
        opportunity_subject_key,
    )
    from fde_api.guidance.models import PresurveyIntake
    from fde_api.research.models import ProjectResearchSubject
    from fde_api.workbench.models import ProjectMember, Project

    from fde_api.workbench.seed import seed_workbench

    seed_workbench(db_session)
    admin = _make_user(db_session)
    owner = _make_user(db_session, role="viewer")
    opp = _confirmed_opportunity(db_session, owner=owner, admin=admin)

    # create_project 自开事务 ⇒ 在测试外层事务中调用会撞嵌套；用独立会话跑
    from fde_api.extensions import db

    with app.app_context():
        # 服务自管事务（内部三段），测试不再用外层 begin() 包裹。
        data = convert_opportunity_to_project(
            actor=admin,
            opportunity_id=opp.id,
            confirm_password=INITIAL_PASSWORD,
        )

    assert data["opportunity"]["status"] == "presales"
    assert data["opportunity"]["presales_owner_user_id"] == owner.id
    project_code = data["project"]["project_code"]

    project = db_session.scalars(
        select(Project).where(Project.project_code == project_code)
    ).first()
    assert project is not None
    assert project.business_line == "FDE_DISPATCH"

    # 售前责任人落库（assign_presales 同语义）
    db_session.expire_all()
    fresh = db_session.get(
        __import__("fde_api.commercial.models", fromlist=["CommercialOpportunity"]).CommercialOpportunity,
        opp.id,
    )
    assert fresh.status == "presales"
    assert fresh.presales_owner_user_id == owner.id

    # 调研对象：subject_key=opp_<id>，tracking_code 自动分配 OPP-xxxx
    subject = find_subject_for_opportunity(db_session, project_id=project.id, opportunity_id=opp.id)
    assert subject is not None
    assert subject.subject_type == "opportunity"
    assert subject.subject_key == opportunity_subject_key(opp.id)
    assert subject.status == "active"

    # 创业者 viewer 成员
    member = db_session.scalars(
        select(ProjectMember)
        .where(ProjectMember.project_id == project.id)
        .where(ProjectMember.user_id == owner.id)
    ).first()
    assert member is not None and member.role == "viewer"

    # 录入卡初稿
    intake = db_session.get(PresurveyIntake, project.id)
    assert intake is not None

    # note 回写项目指针
    assert f"[project={project_code}]" in (fresh.note or "")


def test_convert_is_idempotent_guarded(db_session, app):
    """二次转化 ⇒ 409 opportunity_already_converted / presales_already_assigned。"""
    from fde_api.commercial.conversion_service import (
        ConversionServiceError,
        convert_opportunity_to_project,
    )
    from fde_api.extensions import db
    from fde_api.workbench.seed import seed_workbench

    seed_workbench(db_session)
    admin = _make_user(db_session)
    owner = _make_user(db_session, role="viewer")
    opp = _confirmed_opportunity(db_session, owner=owner, admin=admin)

    with app.app_context():
        convert_opportunity_to_project(
            actor=admin,
            opportunity_id=opp.id,
            confirm_password=INITIAL_PASSWORD,
        )

        db_session.expire_all()
        fresh = db_session.get(
            __import__("fde_api.commercial.models", fromlist=["CommercialOpportunity"]).CommercialOpportunity,
            opp.id,
        )
        with pytest.raises(ConversionServiceError) as exc:
            convert_opportunity_to_project(
                actor=admin,
                opportunity_id=fresh.id,
                confirm_password=INITIAL_PASSWORD,
            )
        # 二次转化被状态机挡住（商机已 presales ⇒ 状态不再是
        # attribution_confirmed）——fail-closed，不重复立项。
        assert exc.value.code == "opportunity_not_convertible"


def test_convert_requires_admin(db_session):
    from fde_api.commercial.conversion_service import (
        ConversionServiceError,
        convert_opportunity_to_project,
    )

    owner = _make_user(db_session, role="viewer")
    opp = _confirmed_opportunity(
        db_session, owner=owner, admin=_make_user(db_session)
    )
    with pytest.raises(ConversionServiceError) as exc:
        convert_opportunity_to_project(
            actor=owner,
            opportunity_id=opp.id,
            confirm_password=INITIAL_PASSWORD,
        )
    assert exc.value.code == "forbidden"


def test_member_failure_before_phase2_keeps_retry_path_open(db_session, app):
    """②前成员失败 ⇒ 商机仍 attribution_confirmed（主路由可重试收敛）。

    钉 2026-12-12 复盘改法：viewer 成员加入已挪到②大事务之前——该步失败
    不会把商机锁进 presales，重试 convert 全链即可收敛（成员幂等）。
    """
    from unittest.mock import patch

    from fde_api.commercial import conversion_service
    from fde_api.commercial.conversion_service import convert_opportunity_to_project
    from fde_api.projects.service import ProjectServiceError

    from fde_api.workbench.seed import seed_workbench

    seed_workbench(db_session)
    admin = _make_user(db_session)
    owner = _make_user(db_session, role="viewer")
    opp = _confirmed_opportunity(db_session, owner=owner, admin=admin)

    from fde_api.extensions import db

    with app.app_context():
        # 模拟成员加入失败（projects 原语抛错——如 expected_version 过期）
        with patch.object(
            conversion_service,
            "add_presales_viewer_member",
            side_effect=ProjectServiceError(
                "project_version_conflict", "版本冲突", 409
            ),
        ):
            try:
                convert_opportunity_to_project(
                    actor=admin,
                    opportunity_id=opp.id,
                    confirm_password=INITIAL_PASSWORD,
                )
            except (
                conversion_service.ConversionServiceError,
                ProjectServiceError,
            ):
                pass
            else:
                raise AssertionError("成员失败应向上传播")

        # 商机不得被锁进 presales（重试路径必须在位）
        db_session.expire_all()
        fresh = db_session.get(
            __import__(
                "fde_api.commercial.models", fromlist=["CommercialOpportunity"]
            ).CommercialOpportunity,
            opp.id,
        )
        assert fresh.status == "attribution_confirmed"
        assert fresh.presales_owner_user_id is None

        # 重试收敛：真实成员原语恢复后整链成功
        data = convert_opportunity_to_project(
            actor=admin, opportunity_id=opp.id, confirm_password=INITIAL_PASSWORD
        )
        assert data["opportunity"]["status"] == "presales"
        # add_project_member 返回序列化成员行（无 changed 键）——钉成员在位即可
        assert data["member"]["user_id"] == owner.id
        assert data["member"]["role"] == "viewer"
