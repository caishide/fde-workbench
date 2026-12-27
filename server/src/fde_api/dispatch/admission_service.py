"""交付者入池申请单服务（衔接方案 §11.12 决策 1A/2A，2026-12-11 拍板）。

把「申请 → 审核 → provisional 预备入池 → 首单验收 → 正式席位」建模成一条
可追溯流程，收口两个此前只靠 admin 手工动作的关键闸位：

- **角色授予**：审核通过 = admin + 密码确认，在同一事务显式写
  ``users.role = 'fde_engineer'``（人工拍板动作，非数据推导——ADR-002
  纪律不破：commercial_role 仍不推导 users.role）；
- **席位与档案**：provisional 档案 ``status='active'`` 但**排除自动撮合**
  （``matching`` 候选池按 admissions 在途 provisional 行过滤）；首单交付
  验收后 ``activate_from_first_delivery`` 在同一事务落 ``seat_fee`` 台账行
  ＋席位激活（复用 ``commercial.activate_seat`` 原语，H-03 互校闸照走）
  ＋申请单转 ``activated``。

**闸位不变量**（不满足即拒绝）：

- 一人同一时刻至多一张在途单（submitted/provisional 部分唯一索引兜底）；
- 审核只接受 ``submitted``；转正只接受 ``provisional``；
- provisional 期间接单闸由 ``deliverer_provisional_filter`` 配合：
  ``claim_package``/正式结算分配拒绝在途 provisional 交付者；
- 证据只存 ``source_uri`` + sha256（红线：材料原件不进仓库/数据库）。

状态机：``submitted → provisional | rejected | withdrawn``；
``provisional → activated``（终态）。rejected/withdrawn 可重新申请新行。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from fde_api.auth.confirm_throttle import confirm_attempts_blocked, record_confirm_failure
from fde_api.auth.models import ROLE_FDE_ENGINEER, ROLE_ADMIN, User
from fde_api.auth.passwords import verify_password
from fde_api.dispatch.errors import DispatchServiceError
from fde_api.dispatch.models import (
    DELIVERER_ADMISSION_STATUSES,
    DelivererAdmission,
    DeliveryPackage,
    FdeProfile,
)
from fde_api.projects.events import record_event

# 注：commercial.models 顶层导入会造成 commercial↔dispatch 包级导入环
# （commercial.models 反向依赖 dispatch.models 的 DATA_ORIGINS/FdeProfile），
# 一律函数内懒导入（架构纯度钉 test_architecture_purity）。

# provisional 档案自动转正的席位期限（1 年，与 activate_seat 家族口径一致）
PROVISIONAL_SEAT_DAYS = 365

_IN_FLIGHT = ("submitted", "provisional")


class AdmissionServiceError(DispatchServiceError):
    """管理端沿用派单蓝图的错误响应，申请人端仍可单独捕获。"""


def _error(code: str, message: str, status: int = 400) -> AdmissionServiceError:
    return AdmissionServiceError(code, message, status)


def _require_admin(actor: User) -> None:
    if actor.role != ROLE_ADMIN:
        raise _error("forbidden", "只有平台管理员可执行该动作。", 403)


def _confirm_password(session: Session, actor: User, password: object) -> None:
    """密码确认（复用 auth 单点 + 15 分钟限流，与 commercial 域同款）。"""
    if not isinstance(password, str) or not password:
        raise _error("confirm_password_required", "请输入当前账号密码以确认该操作。", 401)
    if confirm_attempts_blocked(actor.id):
        raise _error(
            "too_many_attempts",
            "密码确认失败次数过多，请 15 分钟后再试。",
            429,
        )
    current = session.get(User, actor.id)
    if current is None or not verify_password(current.password_hash, password):
        record_confirm_failure(actor.id)
        raise _error("invalid_confirm_password", "密码确认失败。", 401)


def _require_user(session: Session, user_id: str) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise _error("user_not_found", "用户不存在。", 404)
    return user


def _require_uri(uri: object, *, label: str) -> str:
    if not isinstance(uri, str) or not uri.strip() or len(uri.strip()) > 500:
        raise _error("invalid_request", f"{label}须为 500 字符以内的非空指针。")
    return uri.strip()


def _require_sha256(value: object, *, label: str) -> str:
    v = value if isinstance(value, str) else ""
    if len(v) != 64 or any(c not in "0123456789abcdef" for c in v.lower()):
        raise _error("invalid_request", f"{label}须为 64 位十六进制 sha256。")
    return v.lower()


def _in_flight_admission(session: Session, user_id: str) -> DelivererAdmission | None:
    return session.scalars(
        select(DelivererAdmission)
        .where(DelivererAdmission.user_id == user_id)
        .where(DelivererAdmission.status.in_(_IN_FLIGHT))
        .limit(1)
    ).first()


def serialize_admission(row: DelivererAdmission) -> dict[str, Any]:
    """读投影（唯一出口；证据只出指针与指纹，不出内容）。"""
    return {
        "id": row.id,
        "user_id": row.user_id,
        "status": row.status,
        "statement": row.statement,
        "evidence_uri": row.evidence_uri,
        "evidence_sha256": row.evidence_sha256,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "reviewed_by_user_id": row.reviewed_by_user_id,
        "decision_note": row.decision_note,
        "review_evidence_uri": row.review_evidence_uri,
        "review_evidence_sha256": row.review_evidence_sha256,
        "first_delivery_project_id": row.first_delivery_project_id,
        "activated_at": row.activated_at.isoformat() if row.activated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def submit_admission(
    session: Session,
    *,
    actor: User,
    statement: object,
    evidence_uri: object = None,
    evidence_sha256: object = None,
) -> dict[str, Any]:
    """提交入池申请（申请人本人动作；注册仍初始 viewer，零角色触碰）。"""
    if actor.role == ROLE_ADMIN:
        raise _error("invalid_request", "管理员无需申请入池。")
    if _in_flight_admission(session, actor.id) is not None:
        raise _error(
            "admission_in_flight",
            "已有在途入池申请（待审核或预备期），不可重复提交。",
            409,
        )
    if not isinstance(statement, str) or not statement.strip():
        raise _error("invalid_request", "申请陈述须为非空文本。")
    statement = statement.strip()
    if len(statement) > 500:
        raise _error("invalid_request", "申请陈述须为 500 字以内。")
    uri = _require_uri(evidence_uri, label="能力自证材料指针") if evidence_uri else None
    sha = _require_sha256(evidence_sha256, label="材料 sha256") if evidence_sha256 else None
    if (uri is None) != (sha is None):
        raise _error(
            "invalid_request",
            "能力自证材料指针与 sha256 须成对提供（证据红线：指针 + 指纹）。",
        )
    row = DelivererAdmission(
        user_id=actor.id,
        statement=statement,
        evidence_uri=uri,
        evidence_sha256=sha,
    )
    session.add(row)
    session.flush()
    record_event(
        session,
        actor,
        "deliverer_admission_submitted",
        actor,
        {
            "request_id": str(uuid4()),
            "source": "dispatch_admissions",
            "admission_id": row.id,
            "has_evidence": uri is not None,
        },
    )
    return {"admission": serialize_admission(row), "changed": True}


def review_admission(
    session: Session,
    *,
    actor: User,
    admission_id: str,
    decision: object,
    confirm_password: object = None,
    decision_note: object = None,
    review_evidence_uri: object = None,
    review_evidence_sha256: object = None,
    home_city: object = None,
) -> dict[str, Any]:
    """审核入池申请（admin + 密码双闸）。

    decision='approve'：同一事务一次性显式完成——①``users.role`` 置
    ``fde_engineer``（人工拍板写口，非推导）；②``delivery_eligibility``
    置 ``eligible``；③建 provisional 供给池档案（``status='active'``，
    排自动撮合）；④申请单转 ``provisional``。
    decision='reject'：申请单转 ``rejected``（必附理由），零角色触碰。
    """
    _require_admin(actor)
    _confirm_password(session, actor, confirm_password)
    row = session.get(DelivererAdmission, admission_id)
    if row is None:
        raise _error("admission_not_found", "入池申请单不存在。", 404)
    if row.status != "submitted":
        raise _error(
            "admission_not_reviewable",
            f"申请单状态为 {row.status}，只有 submitted 可审核。",
            409,
        )
    if decision not in ("approve", "reject"):
        raise _error("invalid_request", "decision 必须是 approve/reject 之一。")
    note = decision_note.strip() if isinstance(decision_note, str) else ""
    if decision == "reject" and not note:
        raise _error("invalid_request", "拒绝须附决定说明。")
    review_uri = (
        _require_uri(review_evidence_uri, label="审核依据指针") if review_evidence_uri else None
    )
    review_sha = (
        _require_sha256(review_evidence_sha256, label="审核依据 sha256")
        if review_evidence_sha256
        else None
    )
    if (review_uri is None) != (review_sha is None):
        raise _error(
            "invalid_request", "审核依据指针与 sha256 须成对提供（证据红线）。"
        )

    target = _require_user(session, row.user_id)
    now = datetime.now(timezone.utc)
    row.reviewed_at = now
    row.reviewed_by_user_id = actor.id
    row.decision_note = note or None
    row.review_evidence_uri = review_uri
    row.review_evidence_sha256 = review_sha

    side_effects: dict[str, Any] = {}
    if decision == "approve":
        from fde_api.commercial.models import CommercialEntitlement, DELIVERY_ELIGIBILITIES

        # ① 角色授予（显式人工写口；注册矩阵纪律：不经推导）
        if target.role != ROLE_FDE_ENGINEER:
            side_effects["role"] = {"from": target.role, "to": ROLE_FDE_ENGINEER}
            target.role = ROLE_FDE_ENGINEER
        # ② 交付资格
        entitlement = session.get(
            CommercialEntitlement, row.user_id, with_for_update=True, populate_existing=True
        )
        if entitlement is None:
            entitlement = CommercialEntitlement(user_id=row.user_id)
            if entitlement.delivery_eligibility not in DELIVERY_ELIGIBILITIES:
                entitlement.delivery_eligibility = "none"
            session.add(entitlement)
            session.flush()
        if entitlement.delivery_eligibility != "eligible":
            side_effects["delivery_eligibility"] = {
                "from": entitlement.delivery_eligibility,
                "to": "eligible",
            }
            entitlement.delivery_eligibility = "eligible"
        # ③ provisional 供给池档案（status='active' 但 matching 排除在途
        #    provisional 申请人——见 matching 候选池的排除谓词）
        profile = session.get(FdeProfile, row.user_id, with_for_update=True, populate_existing=True)
        if profile is None:
            from fde_api.dispatch.profiles import create_profile

            city = home_city.strip()[:32] if isinstance(home_city, str) and home_city.strip() else None
            profile = create_profile(session, user_id=row.user_id, home_city=city)
            session.flush()  # 让 Python default（'pending'）先落属性再判态
        # 新建行或注册 pending 行 → active（suspended 不自动解除，须平台显式处理）
        if profile.status in (None, "pending"):
            side_effects["profile_status"] = {"from": profile.status, "to": "active"}
            profile.status = "active"
        session.flush()
        row.status = "provisional"
        record_event(
            session,
            actor,
            "deliverer_admission_approved",
            target,
            {
                "request_id": str(uuid4()),
                "source": "dispatch_admissions",
                "admission_id": row.id,
                "status": "provisional",
                "side_effects": side_effects,
            },
        )
    else:
        row.status = "rejected"
        record_event(
            session,
            actor,
            "deliverer_admission_rejected",
            target,
            {
                "request_id": str(uuid4()),
                "source": "dispatch_admissions",
                "admission_id": row.id,
            },
        )
    session.flush()
    return {"admission": serialize_admission(row), "side_effects": side_effects, "changed": True}


def withdraw_admission(session: Session, *, actor: User, admission_id: str) -> dict[str, Any]:
    """申请人自撤（仅 submitted；provisional 须走平台侧流程）。"""
    row = session.get(DelivererAdmission, admission_id)
    if row is None or row.user_id != actor.id:
        raise _error("admission_not_found", "入池申请单不存在。", 404)
    if row.status != "submitted":
        raise _error(
            "admission_not_withdrawable",
            f"申请单状态为 {row.status}，只有 submitted 可自撤。",
            409,
        )
    row.status = "withdrawn"
    record_event(
        session,
        actor,
        "deliverer_admission_withdrawn",
        actor,
        {
            "request_id": str(uuid4()),
            "source": "dispatch_admissions",
            "admission_id": row.id,
        },
    )
    session.flush()
    return {"admission": serialize_admission(row), "changed": True}


def is_provisional_deliverer(session: Session, user_id: str) -> bool:
    """该用户是否处于 provisional 预备期（接单闸/结算闸的判定原语）。"""
    return (
        session.scalars(
            select(DelivererAdmission.id)
            .where(DelivererAdmission.user_id == user_id)
            .where(DelivererAdmission.status == "provisional")
            .limit(1)
        ).first()
        is not None
    )


def provisional_user_ids(session: Session) -> set[str]:
    """全部在途 provisional 交付者 id（matching 候选池排除用）。"""
    return set(
        session.scalars(
            select(DelivererAdmission.user_id).where(
                DelivererAdmission.status == "provisional"
            )
        ).all()
    )


def activate_from_first_delivery(
    session: Session,
    *,
    actor: User,
    admission_id: str,
    project_id: str,
    confirm_password: object = None,
) -> dict[str, Any]:
    """首单交付验收 → 同事务落 seat_fee 台账行 + 席位激活 + 转正。

    - 只接受 ``provisional``，同项目真实交付包须归本人，实收验收及书面选定同正常扣费；
    - ``project_id`` 必须是 ``status='completed'`` 的已验收项目（首单语义：
      交付完成并验收，不是接单）；
    - 台账行 + 席位激活在同一事务（H-03 互校语义：先记账后激活）；
    - ``activate_seat`` 的幂等闸照走（重复调用 409）。
    """
    from fde_api.commercial.billing_service import CommercialServiceError, charge_first_order_seat_fee
    from fde_api.workbench.models import Project

    _require_admin(actor)
    _confirm_password(session, actor, confirm_password)
    row = session.get(DelivererAdmission, admission_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise _error("admission_not_found", "入池申请单不存在。", 404)
    if row.status != "provisional":
        raise _error(
            "admission_not_provisional",
            f"申请单状态为 {row.status}，只有 provisional 可凭首单转正。",
            409,
        )
    if not isinstance(project_id, str) or not project_id.strip():
        raise _error("invalid_request", "首单项目标识必填。")
    project = session.get(Project, project_id, with_for_update=True, populate_existing=True)
    if project is None:
        raise _error("project_not_found", "首单项目不存在。", 404)
    if project.status != "completed":
        raise _error(
            "project_not_completed",
            "首单语义＝交付完成并验收：项目须 status='completed'。",
            409,
        )
    if row.first_delivery_project_id is not None:
        raise _error("admission_already_activated", "该申请单已绑定首单并转正。", 409)

    # 轮次随方案重发递增，不代表项目内所有方案的时间顺序。
    # 优先取已接单且归本人的包。无匹配时交由同一计费入口区分未接单和归属不符。
    accepted = (DeliveryPackage.dispatch_status == "accepted") & DeliveryPackage.accepted_at.is_not(None)
    owned = (DeliveryPackage.seat_delivery == row.user_id) & (
        DeliveryPackage.accepted_user_id.is_(None) | (DeliveryPackage.accepted_user_id == row.user_id)
    )
    package_id = session.scalar(
        select(DeliveryPackage.id)
        .where(DeliveryPackage.project_id == project.id, DeliveryPackage.data_origin == "real")
        .order_by(
            accepted.desc(), owned.desc().nulls_last(),
            DeliveryPackage.accepted_at, DeliveryPackage.id,
        )
        .limit(1)
        .with_for_update()
    )
    if package_id is None:
        raise _error(
            "delivery_package_required",
            "首单缺少真实交付包，请人工核验履约记录，暂不能转正。",
            409,
        )

    target = _require_user(session, row.user_id)
    now = datetime.now(timezone.utc)

    # U1-B：人工核验不能替代派单记录。仅复用正常首单扣费入口，不另开记账路径。
    expires_at = now + timedelta(days=PROVISIONAL_SEAT_DAYS)
    try:
        charge = charge_first_order_seat_fee(
            session,
            actor=actor,
            user_id=target.id,
            package_id=package_id,
            confirm_password=confirm_password,
            admission_id=row.id,
            seat_expires_at=expires_at,
        )
    except CommercialServiceError as error:
        raise _error(error.code, error.message, error.status) from error

    # 记账与席位激活均成功后，才可绑定首单并转正。
    row.status = "activated"
    row.first_delivery_project_id = project_id
    row.activated_at = now
    record_event(
        session,
        actor,
        "deliverer_admission_activated",
        target,
        {
            "request_id": str(uuid4()),
            "source": "dispatch_admissions",
            "admission_id": row.id,
            "first_delivery_project_id": project_id,
            "seat_expires_at": expires_at.isoformat(),
            "ledger_id": charge["entry"],
        },
    )
    session.flush()
    return {"admission": serialize_admission(row), "changed": True}


__all__ = [
    "DELIVERER_ADMISSION_STATUSES",
    "AdmissionServiceError",
    "DelivererAdmission",
    "activate_from_first_delivery",
    "is_provisional_deliverer",
    "provisional_user_ids",
    "review_admission",
    "serialize_admission",
    "submit_admission",
    "withdraw_admission",
]
