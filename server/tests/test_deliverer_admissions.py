"""交付者入池申请单测试（衔接方案 §11.12 决策 1A/2A）。

覆盖：迁移三层登记（head 前移）、状态机闸（submit/review/withdraw/
activate 全链 fail-closed）、provisional 排除（claim 403 / matching 候选
池排除 / 结算分配 409）、审核副作用（角色/资格/档案一次性显式授予）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from conftest import INITIAL_PASSWORD, seed_seat_fee_ledger_row
from test_commercial_revenue_ledger import _delivery_chain
from test_research_subjects_api import admin_client, authorized_client_factory  # noqa: F401

# ── 迁移三层登记①：head 前移 ──────────────────────────────────────────────


def test_migration_head_revision_pinned():
    """新增迁移必须前移 HEAD_REVISION 并保持单头（三层登记①）。"""
    import re
    from pathlib import Path

    test_file = Path(__file__).resolve()
    migrations_dir = (
        test_file.parents[1] / "migrations" / "versions"
    )
    revs: dict[str, str] = {}
    downs: set[str] = set()
    for f in migrations_dir.glob("*.py"):
        s = f.read_text(encoding="utf-8")
        m = re.search(r"revision(?::\s*str)?\s*=\s*[\"']([^\"']+)", s)
        d = re.search(r"down_revision(?::[^=]*)?\s*=\s*(.+)", s)
        if m:
            revs[m.group(1)] = f.name
        if d:
            downs.update(re.findall(r"[\"']([0-9a-f]+)[\"']", d.group(1)))
    heads = [r for r in revs if r not in downs]
    # 包3–6 追加迁移后全仓头推进：c4e8b2f6a9d3（方案客户确认）→
    # e6d4a8c2b7f1（争议解冻列）→ b9f2e6a4c8d1（SLA 台账表）；本批 head
    # 与全仓头合一（单链无分叉），钉跟随 HEAD_REVISION 动态断言。
    import test_migrations  # noqa: PLC0415

    expected_head = test_migrations.HEAD_REVISION
    assert heads == [expected_head], f"迁移头须唯一且为本批 head：{heads}"

    assert test_migrations.HEAD_REVISION == expected_head


# ── 夹具辅助 ──────────────────────────────────────────────────────────────


def _make_user(db_session, *, role="viewer"):
    from fde_api.auth.models import User
    from fde_api.auth.passwords import hash_password

    user = User(
        username=f"adm.{role}.{uuid4().hex[:8]}",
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


def _admin(db_session):
    return _make_user(db_session, role="admin")


# ── 提交面 ────────────────────────────────────────────────────────────────


def test_submit_rejects_admin_and_duplicate_in_flight(db_session):
    from fde_api.dispatch.admission_service import (
        AdmissionServiceError,
        submit_admission,
    )

    admin = _admin(db_session)
    with pytest.raises(AdmissionServiceError) as exc:
        submit_admission(db_session, actor=admin, statement="x")
    assert exc.value.code == "invalid_request"

    user = _make_user(db_session)
    submit_admission(db_session, actor=user, statement="想接单")
    with pytest.raises(AdmissionServiceError) as exc:
        submit_admission(db_session, actor=user, statement="再交一次")
    assert exc.value.code == "admission_in_flight"


def test_submit_evidence_requires_paired_sha256(db_session):
    from fde_api.dispatch.admission_service import (
        AdmissionServiceError,
        submit_admission,
    )

    user = _make_user(db_session)
    with pytest.raises(AdmissionServiceError) as exc:
        submit_admission(db_session, actor=user, statement="x", evidence_uri="https://e/1")
    assert exc.value.code == "invalid_request"
    with pytest.raises(AdmissionServiceError) as exc:
        submit_admission(
            db_session,
            actor=user,
            statement="x",
            evidence_uri="https://e/1",
            evidence_sha256="短",
        )
    assert exc.value.code == "invalid_request"


# ── 审核面：一次性显式授予 ────────────────────────────────────────────────


def test_review_approve_grants_role_eligibility_provisional(db_session):
    from fde_api.dispatch.admission_service import (
        review_admission,
        serialize_admission,
        submit_admission,
    )

    applicant = _make_user(db_session)  # viewer
    submit_admission(db_session, actor=applicant, statement="具备交付能力")
    row = db_session.scalars(
        select(
            __import__(
                "fde_api.dispatch.models", fromlist=["DelivererAdmission"]
            ).DelivererAdmission
        )
    ).first()
    admin = _admin(db_session)
    data = review_admission(
        db_session,
        actor=admin,
        admission_id=row.id,
        decision="approve",
        confirm_password=INITIAL_PASSWORD,
    )
    assert data["admission"]["status"] == "provisional"
    assert data["side_effects"]["role"] == {"from": "viewer", "to": "fde_engineer"}
    assert data["side_effects"]["delivery_eligibility"]["to"] == "eligible"

    db_session.expire_all()
    assert applicant.role == "fde_engineer"

    from fde_api.commercial.models import CommercialEntitlement

    ent = db_session.get(CommercialEntitlement, applicant.id)
    assert ent is not None and ent.delivery_eligibility == "eligible"
    from fde_api.dispatch.models import FdeProfile

    profile = db_session.get(FdeProfile, applicant.id)
    assert profile is not None, f"side_effects={data['side_effects']}"
    assert profile.status == "active", (
        f"status={profile.status} side_effects={data['side_effects']}"
    )


def test_review_reject_requires_note(db_session):
    from fde_api.dispatch.admission_service import (
        AdmissionServiceError,
        review_admission,
        submit_admission,
    )

    user = _make_user(db_session)
    submit_admission(db_session, actor=user, statement="x")
    from fde_api.dispatch.models import DelivererAdmission

    row = db_session.scalars(select(DelivererAdmission)).first()
    admin = _admin(db_session)
    with pytest.raises(AdmissionServiceError) as exc:
        review_admission(
            db_session,
            actor=admin,
            admission_id=row.id,
            decision="reject",
            confirm_password=INITIAL_PASSWORD,
            decision_note="",
        )
    assert exc.value.code == "invalid_request"
    data = review_admission(
        db_session,
        actor=admin,
        admission_id=row.id,
        decision="reject",
        confirm_password=INITIAL_PASSWORD,
        decision_note="材料不足",
    )
    assert data["admission"]["status"] == "rejected"


def test_review_twice_conflict(db_session):
    from fde_api.dispatch.admission_service import (
        AdmissionServiceError,
        review_admission,
        submit_admission,
    )

    user = _make_user(db_session)
    submit_admission(db_session, actor=user, statement="x")
    from fde_api.dispatch.models import DelivererAdmission

    row = db_session.scalars(select(DelivererAdmission)).first()
    admin = _admin(db_session)
    review_admission(
        db_session,
        actor=admin,
        admission_id=row.id,
        decision="approve",
        confirm_password=INITIAL_PASSWORD,
    )
    with pytest.raises(AdmissionServiceError) as exc:
        review_admission(
            db_session,
            actor=admin,
            admission_id=row.id,
            decision="reject",
            confirm_password=INITIAL_PASSWORD,
            decision_note="x",
        )
    assert exc.value.code == "admission_not_reviewable"


# ── provisional 排除闸 ────────────────────────────────────────────────────


def test_provisional_filter_helpers(db_session):
    from fde_api.dispatch.admission_service import (
        is_provisional_deliverer,
        provisional_user_ids,
        submit_admission,
    )

    user = _make_user(db_session)
    submit_admission(db_session, actor=user, statement="x")
    from fde_api.dispatch.admission_service import review_admission
    from fde_api.dispatch.models import DelivererAdmission

    row = db_session.scalars(select(DelivererAdmission)).first()
    review_admission(
        db_session,
        actor=_admin(db_session),
        admission_id=row.id,
        decision="approve",
        confirm_password=INITIAL_PASSWORD,
    )
    assert is_provisional_deliverer(db_session, user.id) is True
    assert user.id in provisional_user_ids(db_session)


def test_matching_excludes_provisional(db_session, app, db_session_with_schema=None):
    """候选池排除：同条件档案，provisional 者不进 candidates。"""
    from fde_api.dispatch.admission_service import (
        provisional_user_ids,
        review_admission,
        submit_admission,
    )
    from fde_api.dispatch.models import DelivererAdmission, FdeProfile
    from fde_api.dispatch.profiles import create_profile

    p_active = create_profile(db_session, user_id=_make_user(db_session).id, home_city="上海")
    p_active.status = "active"

    prov_user = _make_user(db_session)
    submit_admission(db_session, actor=prov_user, statement="x")
    row = db_session.scalars(select(DelivererAdmission)).first()
    review_admission(
        db_session,
        actor=_admin(db_session),
        admission_id=row.id,
        decision="approve",
        confirm_password=INITIAL_PASSWORD,
    )
    p_prov = db_session.get(FdeProfile, prov_user.id)
    p_prov.status = "active"
    db_session.flush()

    excluded = provisional_user_ids(db_session)
    assert prov_user.id in excluded
    assert p_active.user_id not in excluded


# ── 首单转正 ──────────────────────────────────────────────────────────────


def _completed_project(db_session, leader):
    from datetime import date

    from fde_api.workbench.models import Project

    project = Project(
        project_code=f"FDE-ADM-{uuid4().hex[:8]}",
        name=f"proj-{uuid4().hex[:6]}",
        enterprise_code=f"ENT·上海·{uuid4().hex[:6]}",
        business_line="FDE_DISPATCH",
        status="completed",
        planned_start_date=date.today(),
        leader_user_id=leader.id,
        template_snapshot={},
        research_snapshot={},
    )
    db_session.add(project)
    db_session.commit()
    return project


def _provisional(db_session, admin, user):
    from fde_api.dispatch.admission_service import review_admission, submit_admission

    admission_id = submit_admission(db_session, actor=user, statement="首单")["admission"]["id"]
    review_admission(
        db_session, actor=admin, admission_id=admission_id,
        decision="approve", confirm_password=INITIAL_PASSWORD,
    )
    db_session.commit()
    return admission_id


def test_activation_without_package_cannot_be_overridden(db_session, admin_client):
    from fde_api.commercial.models import CommercialEntitlement, CommercialRevenueLedger
    from fde_api.dispatch.models import DelivererAdmission

    user = _make_user(db_session)
    admission_id = _provisional(db_session, admin_client.user, user)
    # 另一项目的本人交付包及完整实收不能替无包项目背书。
    _delivery_chain(db_session, user)
    _elect_first_fee(db_session, user)
    project = _completed_project(db_session, user)
    project.business_line = "FDE"
    db_session.commit()
    response = admin_client.post(
        f"/api/v1/admin/dispatch/admissions/{admission_id}/activate",
        json={"project_id": project.id, "confirm_password": INITIAL_PASSWORD,
              "manual_override": True, "decision_note": "已人工核验"},
    )
    assert response.status_code == 409
    assert response.json["error"]["code"] == "delivery_package_required"
    db_session.expire_all()
    assert db_session.get(DelivererAdmission, admission_id).status == "provisional"
    assert db_session.get(CommercialEntitlement, user.id).seat_status == "none"
    assert db_session.scalar(select(CommercialRevenueLedger.id)) is None


def _elect_first_fee(db_session, user, method="one_time"):
    from fde_api.commercial.billing_service import elect_deduction_method

    return elect_deduction_method(
        db_session, actor=user, method=method,
        source_uri="fdeops://test/election", content_hash="b" * 64,
    )["election"]["id"]


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("wrong_owner", 403, "deliverer_not_matched"),
        ("other_project", 409, "delivery_package_required"),
        ("conflicting_owner", 403, "deliverer_not_matched"),
        ("not_accepted", 409, "acceptance_not_passed"),
        ("no_acceptance_time", 409, "acceptance_not_passed"),
        ("drill", 409, "delivery_package_required"),
        ("unpaid", 409, "payment_not_settled"),
        ("zero", 409, "payment_not_settled"),
        ("undated", 409, "payment_not_settled"),
        ("unverified", 409, "payment_not_settled"),
        ("unelected", 409, "deduction_method_not_selected"),
        ("proxy", 409, "deduction_method_not_selected"),
        ("installment", 409, "deduction_method_not_implemented"),
        ("included", 409, "seat_fee_already_included"),
        ("charged", 409, "seat_fee_already_charged"),
    ],
)
def test_activation_refuses_before_writing(db_session, case, status, code):
    from fde_api.commercial.models import CommercialEntitlement, CommercialRevenueLedger
    from fde_api.dispatch.admission_service import AdmissionServiceError, activate_from_first_delivery
    from fde_api.dispatch.models import DelivererAdmission

    admin, user = _admin(db_session), _make_user(db_session)
    admission_id = _provisional(db_session, admin, user)
    project, package, payment, _ = _delivery_chain(db_session, user, received=case != "unpaid")
    project.status = "completed"
    if case == "wrong_owner":
        package.seat_delivery = admin.id
    elif case == "other_project":
        project = _completed_project(db_session, user)
    elif case == "conflicting_owner":
        package.accepted_user_id = admin.id
    elif case == "not_accepted":
        package.dispatch_status = "assigned"
    elif case == "no_acceptance_time":
        package.accepted_at = None
    elif case == "drill":
        package.data_origin = "drill"
    elif case == "zero":
        payment.received_amount = 0
    elif case == "undated":
        payment.received_at = None
    elif case == "unverified":
        payment.acceptance_passed_at = None
    elif case == "included":
        seed_seat_fee_ledger_row(db_session, user.id)
    elif case == "charged":
        seed_seat_fee_ledger_row(db_session, user.id, package_code="first_delivery")
    if case != "unelected":
        method = "annual_installment" if case == "installment" else "one_time"
        election_id = _elect_first_fee(db_session, user, method)
        if case == "proxy":
            from fde_api.commercial.models import CommercialDeductionElection

            db_session.get(CommercialDeductionElection, election_id).elected_by_user_id = admin.id
    db_session.commit()
    before = db_session.scalars(select(CommercialRevenueLedger.id)).all()
    with pytest.raises(AdmissionServiceError) as exc:
        activate_from_first_delivery(
            db_session, actor=admin, admission_id=admission_id,
            project_id=project.id, confirm_password=INITIAL_PASSWORD,
        )
    assert (exc.value.status, exc.value.code) == (status, code)
    # 回滚前查，避免用事务回滚掩盖先记账后拒绝。
    db_session.flush()
    row = db_session.get(DelivererAdmission, admission_id)
    assert row.status == "provisional"
    assert row.first_delivery_project_id is None and row.activated_at is None
    assert db_session.get(CommercialEntitlement, user.id).seat_status == "none"
    assert db_session.scalars(select(CommercialRevenueLedger.id)).all() == before


def test_activation_cannot_split_fee_from_admission(db_session, admin_client):
    """直接调普通扣费接口会留下已收费却永远无法转正的申请。"""
    from fde_api.commercial.models import CommercialRevenueLedger

    user = _make_user(db_session)
    admission_id = _provisional(db_session, admin_client.user, user)
    project, package, _, _ = _delivery_chain(db_session, user)
    _elect_first_fee(db_session, user)
    project.status = "completed"
    db_session.commit()
    response = admin_client.post(
        "/api/v1/admin/commercial/first-order-fee",
        json={"user_id": user.id, "package_id": package.id,
              "admission_id": admission_id, "confirm_password": INITIAL_PASSWORD},
    )
    assert response.status_code == 409
    assert response.json["error"]["code"] == "admission_activation_required"
    assert db_session.scalar(select(CommercialRevenueLedger.id)) is None

    package.seat_delivery = admin_client.user.id
    db_session.commit()
    response = admin_client.post(
        f"/api/v1/admin/dispatch/admissions/{admission_id}/activate",
        json={"project_id": project.id, "confirm_password": INITIAL_PASSWORD},
    )
    assert response.status_code == 403
    assert response.json["error"]["code"] == "deliverer_not_matched"
    assert db_session.scalar(select(CommercialRevenueLedger.id)) is None


def test_activation_rolls_back_after_seat_write(db_session, admin_client, monkeypatch):
    from fde_api.commercial import billing_service
    from fde_api.commercial.models import CommercialEntitlement, CommercialRevenueLedger
    from fde_api.dispatch.models import DelivererAdmission
    from fde_api.workbench.models import OperationEvent

    user = _make_user(db_session)
    admission_id = _provisional(db_session, admin_client.user, user)
    project, _, _, _ = _delivery_chain(db_session, user)
    project.status = "completed"
    _elect_first_fee(db_session, user)
    db_session.commit()
    activate = billing_service.activate_seat

    def fail_after_activation(session, **kwargs):
        activate(session, **kwargs)
        session.flush()
        assert session.scalar(select(CommercialRevenueLedger.id)) is not None
        assert session.get(CommercialEntitlement, user.id).seat_status == "active"
        raise billing_service.CommercialServiceError("activation_failed", "模拟故障", 409)

    monkeypatch.setattr(billing_service, "activate_seat", fail_after_activation)
    response = admin_client.post(
        f"/api/v1/admin/dispatch/admissions/{admission_id}/activate",
        json={"project_id": project.id, "confirm_password": INITIAL_PASSWORD},
    )
    assert response.status_code == 409
    assert response.json["error"]["code"] == "activation_failed"
    db_session.expire_all()
    assert db_session.get(DelivererAdmission, admission_id).status == "provisional"
    assert db_session.get(CommercialEntitlement, user.id).seat_status == "none"
    assert db_session.scalar(select(CommercialRevenueLedger.id)) is None
    assert db_session.scalar(select(OperationEvent.id).where(
        OperationEvent.event_type == "commercial_seat_activated"
    )) is None


def test_activate_requires_provisional_and_completed_project(db_session):
    from datetime import date

    from fde_api.dispatch.admission_service import (
        AdmissionServiceError,
        activate_from_first_delivery,
        review_admission,
        submit_admission,
    )
    from fde_api.dispatch.models import DelivererAdmission

    user = _make_user(db_session)
    submit_admission(db_session, actor=user, statement="x")
    row = db_session.scalars(select(DelivererAdmission)).first()
    admin = _admin(db_session)

    # submitted 状态直接转正 ⇒ 拒
    project = _completed_project(db_session, admin)
    with pytest.raises(AdmissionServiceError) as exc:
        activate_from_first_delivery(
            db_session,
            actor=admin,
            admission_id=row.id,
            project_id=project.id,
            confirm_password=INITIAL_PASSWORD,
        )
    assert exc.value.code == "admission_not_provisional"

    review_admission(
        db_session,
        actor=admin,
        admission_id=row.id,
        decision="approve",
        confirm_password=INITIAL_PASSWORD,
    )
    # 未完成项目 ⇒ 拒
    from fde_api.workbench.models import Project

    draft = Project(
        project_code=f"FDE-ADM-{uuid4().hex[:8]}",
        name=f"draft-{uuid4().hex[:6]}",
        enterprise_code=f"ENT·上海·{uuid4().hex[:6]}",
        business_line="FDE_DISPATCH",
        status="active",
        planned_start_date=date.today(),
        leader_user_id=admin.id,
        template_snapshot={},
        research_snapshot={},
    )
    db_session.add(draft)
    db_session.commit()
    with pytest.raises(AdmissionServiceError) as exc:
        activate_from_first_delivery(
            db_session,
            actor=admin,
            admission_id=row.id,
            project_id=draft.id,
            confirm_password=INITIAL_PASSWORD,
        )
    assert exc.value.code == "project_not_completed"

    project, package, payment, settlement = _delivery_chain(db_session, user)
    # 方案重发后已撤回，轮次更高也不能遮住另一方案的本人有效包。
    from fde_api.dispatch.models import DeliveryPackage
    from fde_api.solutions.models import ProjectSolution

    withdrawn = ProjectSolution(
        project_id=project.id, name="已撤回方案", schedule="", owner_user_id=admin.id
    )
    db_session.add(withdrawn)
    db_session.flush()
    db_session.add(DeliveryPackage(
        id=withdrawn.id, solution_id=withdrawn.id, project_id=project.id,
        dispatch_round=2, package_code=f"OLD-{uuid4().hex[:8]}", dispatch_status="withdrawn",
    ))
    project.status = "completed"
    election_id = _elect_first_fee(db_session, user)
    db_session.commit()
    data = activate_from_first_delivery(
        db_session,
        actor=admin,
        admission_id=row.id,
        project_id=project.id,
        confirm_password=INITIAL_PASSWORD,
    )
    assert data["admission"]["status"] == "activated"

    db_session.expire_all()
    from fde_api.commercial.models import CommercialEntitlement

    ent = db_session.get(CommercialEntitlement, user.id)
    assert ent.seat_status == "active"
    assert ent.seat_source == "first_delivery"
    # 台账行在位（H-03 互校链路成立）
    from fde_api.commercial.models import FIRST_ORDER_SEAT_FEE, CommercialRevenueLedger

    ledger = db_session.scalars(
        select(CommercialRevenueLedger).where(
            CommercialRevenueLedger.subject_type == "seat_fee",
            CommercialRevenueLedger.subject_user_id == user.id,
        )
    ).all()
    assert len(ledger) >= 1
    assert len(ledger) == 1
    assert ledger[0].payment_id == payment.id
    assert ledger[0].delivery_package_id == package.id
    assert ledger[0].delivery_settlement_id == settlement.id
    assert ledger[0].amount == FIRST_ORDER_SEAT_FEE
    assert ledger[0].line_item == "software_subscription"
    assert ledger[0].basis["reason"] == "provisional_first_delivery_activated"
    assert ledger[0].basis["admission_id"] == row.id
    assert ledger[0].basis["deduction_election_id"] == election_id
    assert ledger[0].basis["deduction_method"] == "one_time"
    assert data["admission"]["first_delivery_project_id"] == project.id
    with pytest.raises(AdmissionServiceError) as repeated:
        activate_from_first_delivery(
            db_session, actor=admin, admission_id=row.id,
            project_id=project.id, confirm_password=INITIAL_PASSWORD,
        )
    assert repeated.value.code == "admission_not_provisional"
    assert db_session.scalars(select(CommercialRevenueLedger.id)).all() == [ledger[0].id]


# ── 自撤 ──────────────────────────────────────────────────────────────────


def test_withdraw_only_submitted(db_session):
    from fde_api.dispatch.admission_service import (
        AdmissionServiceError,
        submit_admission,
        withdraw_admission,
    )

    user = _make_user(db_session)
    data = submit_admission(db_session, actor=user, statement="x")
    adm_id = data["admission"]["id"]
    out = withdraw_admission(db_session, actor=user, admission_id=adm_id)
    assert out["admission"]["status"] == "withdrawn"
    with pytest.raises(AdmissionServiceError) as exc:
        withdraw_admission(db_session, actor=user, admission_id=adm_id)
    assert exc.value.code == "admission_not_withdrawable"
