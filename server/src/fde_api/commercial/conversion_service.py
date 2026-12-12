"""商业商机 → 派单项目转化服务（衔接方案 §11.12 决策 3A，2026-12-11 拍板）。

把「已确权商机 → FDE_DISPATCH 项目」建成本仓缺失的衔接枢纽（A 席复核
P0-4：商机→项目转化缺失＋``assign_presales`` 落库断点）。与
``leads`` 受理层**正交不合并**——受理层无渠道/归属/保护期/售前语义，
转化链只在商业域内闭环。

**事务边界**（§11.15 实现形态 A）：``create_project`` 自开事务，无法嵌进
外层；本服务复用 ``projects.service`` 的既有事务外原语组合，转化动作本身
按「三段可恢复」编排——

1. **前置校验**（零写入）：商机须 ``attribution_confirmed``、归属人/售前
   责任人在位、项目编码/企业代号齐备；
2. **同事务转化**（一个事务原子）：项目 + 售前责任人落库（直接写商机行，
   语义与 ``assign_presales`` 一致：落 ``presales_owner_user_id``、状态推
   ``presales``、快照留痕）+ ``subject_key='opp_<商机id>'`` 调研对象 +
   创业者 viewer 成员 + 商机行 ``project_code`` 指针回写；
3. 失败整体回滚，无半成品项目。

**指针纪律**（§11.15）：调研对象 ``subject_key=opp_<商机id>``（项目内唯一
约束背书 1:1）；``tracking_code`` 保持系统自动分配 ``OPP-xxxx`` 流水码
语义不占用。

admin + 密码双闸（高风险写，与 assign_presales 同款）。
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from fde_api.auth.confirm_throttle import confirm_attempts_blocked, record_confirm_failure
from fde_api.auth.models import ROLE_ADMIN, User
from fde_api.auth.passwords import verify_password
from fde_api.commercial.models import CommercialOpportunity
from fde_api.projects.events import record_event


class ConversionServiceError(Exception):
    """商机转化服务错误（code/message/status 三元，路由层统一转 JSON）。"""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _error(code: str, message: str, status: int = 400) -> ConversionServiceError:
    return ConversionServiceError(code, message, status)


def _confirm_password(session: Session, actor: User, password: object) -> None:
    """密码确认（复用 auth 单点 + 15 分钟限流，与 commercial 域同款）。"""
    if not isinstance(password, str) or not password:
        raise _error("confirm_password_required", "请输入当前账号密码以确认该操作。", 401)
    if confirm_attempts_blocked(actor.id):
        raise _error("too_many_attempts", "密码确认失败次数过多，请 15 分钟后再试。", 429)
    current = session.get(User, actor.id)
    if current is None or not verify_password(current.password_hash, password):
        record_confirm_failure(actor.id)
        raise _error("invalid_confirm_password", "密码确认失败。", 401)


def opportunity_subject_key(opportunity_id: str) -> str:
    """商机 → 调研对象的稳定指针（``opp_<商机id去连字符>``，40 字符 ≤100）。

    ``_STABLE_KEY``（``^[a-z][a-z0-9_]*$``）**不容许连字符**——商机 id 是
    36 字符 UUID（含 ``-``），故派生时去掉 ``-`` 只留小写十六进制
    （``opp_`` 前缀 + 32 字符）。项目内唯一约束
    ``uq_project_research_subjects_project_key`` 背书「一商机一 subject」；
    同一 id 派生恒定 ⇒ 可反查（``find_subject_for_opportunity``）。
    """
    return f"opp_{opportunity_id.replace('-', '').lower()}"


def find_subject_for_opportunity(
    session: Session, *, project_id: str, opportunity_id: str
):
    """按稳定指针反查调研对象（项目域内）；不存在返回 None。"""
    from fde_api.research.models import ProjectResearchSubject

    return session.scalars(
        select(ProjectResearchSubject)
        .where(ProjectResearchSubject.project_id == project_id)
        .where(ProjectResearchSubject.subject_key == opportunity_subject_key(opportunity_id))
        .limit(1)
    ).first()


def convert_opportunity_to_project(
    *,
    actor: User,
    opportunity_id: str,
    confirm_password: object = None,
    planned_start_date: object = None,
    module_keys: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """已确权商机 → FDE_DISPATCH 项目（admin + 密码；单事务原子）。

    前置（全部 fail-closed）：

    - 商机 ``status='attribution_confirmed'``（第③步已过；更早状态说明
      归属未定，更晚状态说明已进入售前/撮合/结算，不许二次立项）；
    - 归属人在位（``attribution_owner_user_id`` 非空——模型 CHECK 联锁
      已保证与 ``attribution_confirmed_at`` 成套）；
    - ``presales_owner_user_id`` 为空（本动作就是落这一跳；已有值说明
      已被 ``assign_presales`` 处理过，不允许覆盖）；
    - 该商机未挂过项目（全仓按 ``subject_key=opp_<id>`` 反查为零命中）。
    """
    from fde_api.guidance.service import _validated_intake_fields
    from fde_api.guidance.models import PresurveyIntake
    from fde_api.projects.service import create_project
    from fde_api.research.subject_service import create_subject_in_transaction
    from fde_api.workbench.models import ModuleCatalog, Project

    if actor.role != ROLE_ADMIN:
        raise _error("forbidden", "只有平台管理员可执行商机转化。", 403)
    # 密码确认走**独立短会话**（不并入调用方事务——调用方可能已开事务，
    # 跨连接写同一行会互锁；2026-12-11 实测）。
    from fde_api.extensions import db as _pwd_db

    pwd_session = _pwd_db.session()
    try:
        _confirm_password(pwd_session, actor, confirm_password)
    finally:
        pwd_session.close()

    # ★读阶段用**独立短会话**（不持锁、不跨阶段）：调用方可能已开事务
    # （路由层 db.session().begin()），若此处 FOR UPDATE 后不提交，下一阶段
    # 用另一连接取同一行 ⇒ 永久互锁（2026-12-11 实测卡死 4h）。写入阶段
    # 才在单一事务内 FOR UPDATE。
    from fde_api.extensions import db as _db

    read_session = _db.session()
    try:
        row = read_session.get(CommercialOpportunity, opportunity_id)
        if row is None:
            raise _error("opportunity_not_found", "商机不存在。", 404)
        # 会话关闭前提取纯标量（避免 DetachedInstanceError）
        opp_title = row.title
        opp_enterprise_code = row.enterprise_code
        opp_note = row.note or ""
        opp_status = row.status
        owner_id = row.attribution_owner_user_id
        presales_assigned = row.presales_owner_user_id is not None
    finally:
        read_session.close()
    if opp_status != "attribution_confirmed":
        raise _error(
            "opportunity_not_convertible",
            f"商机状态为 {opp_status}，只有已确认归属（attribution_confirmed）"
            "的商机可转化为派单项目。",
            409,
        )
    if not owner_id:
        raise _error(
            "attribution_owner_missing", "商机归属人缺失，不可转化。", 409
        )
    if presales_assigned:
        raise _error(
            "presales_already_assigned",
            "该商机已落售前责任人（assign_presales），不可重复转化。",
            409,
        )

    # 幂等反查：任意既有项目挂过本商机 ⇒ 拒（一商机一项目）
    from fde_api.research.models import ProjectResearchSubject as PRS

    read_session2 = _db.session()
    try:
        existing = read_session2.scalars(
            select(PRS.id)
            .where(PRS.subject_key == opportunity_subject_key(opportunity_id))
            .limit(1)
        ).first()
    finally:
        read_session2.close()
    if existing is not None:
        raise _error(
            "opportunity_already_converted",
            "该商机已转化为项目（调研对象指针在位），不可重复转化。",
            409,
        )

    owner_session = _db.session()
    try:
        owner = owner_session.get(User, owner_id)
    finally:
        owner_session.close()
    if owner is None:
        raise _error("attribution_owner_missing", "归属人账号不存在。", 404)

    # ① 项目（复用 create_project 事务外原语——自开事务，先落项目）
    # 无 template_version_id 时 projects 侧要求 project_snapshot（modules
    # 非空闭集）：转化面取「pre_diagnosis」单模块最小快照（交付者接单后
    # 可在项目内增删模块，转化只负责把树立起来）。
    from fde_api.extensions import db as _db

    snapshot_session = _db.session()
    catalog_key = snapshot_session.scalars(
        select(ModuleCatalog.module_key)
        .where(ModuleCatalog.is_active.is_(True))
        .order_by(ModuleCatalog.sort_order)
        .limit(1)
    ).first()
    snapshot_session.close()
    if catalog_key is None:
        raise _error(
            "module_catalog_empty", "模块目录为空，无法构建项目快照。", 409
        )
    input: dict[str, Any] = {
        "name": opp_title,
        "enterprise_code": opp_enterprise_code,
        "business_line": "FDE_DISPATCH",
        # leader 须 admin/project_lead（projects 侧硬闸）：平台转化执行人持leader，
        # 创业者（归属人）以 viewer 成员进项目（§11.12 决策：外行不持管理权）。
        "leader_user_id": actor.id,
        "background": opp_note,
        "notes": f"商机转化（opportunity={opportunity_id}）",
        "creation_source": "manual",
        "project_snapshot": {
            "modules": [
                {
                    "module_key": catalog_key,
                    "tasks": [
                        {
                            "task_key": f"{catalog_key}_presales_handover",
                            "name": "售前交接与启动建档",
                            "description": "商机转化的首个交付任务（S5 启动建档）。",
                            "duration_days": 1,
                            "default_assignee_role": "fde_engineer",
                            "dependency_keys": [],
                            "sort_order": 0,
                        }
                    ],
                }
            ]
        },
    }
    if planned_start_date is not None:
        input["planned_start_date"] = planned_start_date
    else:
        # projects._date_value 只收 ISO 字符串（None 即 ValueError）——
        # 转化面缺省取今日（派单项目立即排程）。
        from datetime import date as _date

        input["planned_start_date"] = _date.today().isoformat()
    input["module_keys"] = (
        [catalog_key] if not module_keys else [k for k in module_keys if k]
    )
    created = create_project(actor=actor, input=input)
    project_id = created["id"]

    # ② 售前责任人/调研对象/录入卡/商机回写——本段自开第二事务；
    #    失败时商机仍 attribution_confirmed（可重跑，项目留孤树由 ops 清理）。
    # ★成员加入前置于②（2026-12-12 复盘修）：原顺序在②提交后才加 viewer，
    #   该步失败 ⇒ 商机已锁 presales、重试被②前置闸 409 挡死、归属人又
    #   看不见项目——不可恢复窗口。挪前后：①/②失败均可经主路由重试收敛
    #   （成员加入幂等）；唯一残余场景是②提交后进程崩溃（耐久态全对，
    #   缺成员行时独立调用 add_presales_viewer_member 即可补）。
    member_result = add_presales_viewer_member(
        actor=actor, project_id=project_id, user_id=owner.id
    )

    from fde_api.extensions import db

    session2 = db.session()
    try:
        with session2.begin():
            opp = session2.get(CommercialOpportunity, opportunity_id, with_for_update=True)
            if opp is None or opp.presales_owner_user_id is not None:
                raise _error(
                    "presales_already_assigned", "商机售前责任人已被并发落库。", 409
                )
            project = session2.get(Project, project_id, with_for_update=True)
            if project is None:
                raise _error("project_not_found", "转化项目不存在。", 404)

            # ②-a 售前责任人落库（= assign_presales 的写面：owner/status/快照）
            from fde_api.commercial.attribution_service import rule_status_snapshot

            opp.presales_owner_user_id = owner.id
            opp.status = "presales"
            opp.rule_snapshot = rule_status_snapshot(session2)
            session2.flush()
            record_event(
                session2,
                actor,
                "commercial_opportunity_presales_assigned",
                actor,
                {
                    "request_id": str(uuid4()),
                    "opportunity_id": opp.id,
                    "presales_owner_user_id": owner.id,
                    "via": "conversion_service",
                },
            )

            # ②-b 商机调研对象（subject_key=opp_<id> 稳定指针；tracking_code
            #     保持自动分配 OPP-xxxx 不占用）
            subject = create_subject_in_transaction(
                session=session2,
                actor=actor,
                project=project,
                input={
                    "subject_type": "opportunity",
                    "subject_key": opportunity_subject_key(opp.id),
                    "name": opp.title,
                    "description": f"商机转化挂载（enterprise={opp.enterprise_code}）",
                    "sort_order": 10,
                },
            )

            # ②-c 创业者（归属人）viewer 成员——**不在此自建 ProjectMember
            #     谓词**（可见性谓词钉：成员面只走 projects/permissions 统一
            #     入口）；成员写入改由第三段复用 add_project_member 原语
            #     （自带幂等 duplicate_project_member 与 can_manage 判定）。

            # ②-d 录入卡初稿（S1-S2 卡：字段闭集由 _validated_intake_fields 把守；
            #     空卡即建行，创业者可写〔P0-7 已放宽为成员可写〕）
            if session2.get(PresurveyIntake, project.id) is None:
                fields = _validated_intake_fields(
                    {
                        "customer_vision": "",
                        "notes": f"商机报备摘录：{opp.note or ''}"[:500],
                    }
                )
                session2.add(
                    PresurveyIntake(
                        project_id=project.id, updated_by_user_id=actor.id, **fields
                    )
                )

            # ②-e 商机行回写项目指针（note 语义内追加，不新增列——零迁移）
            marker = f"[project={project.project_code}]"
            if marker not in (opp.note or ""):
                base = (opp.note or "").rstrip()
                opp.note = f"{base} {marker}".strip()[:500]

            record_event(
                session2,
                actor,
                "commercial_opportunity_converted_to_project",
                actor,
                {
                    "request_id": str(uuid4()),
                    "opportunity_id": opp.id,
                    "project_id": project.id,
                    "project_code": project.project_code,
                    "subject_id": subject.id,
                    "presales_owner_user_id": owner.id,
                },
            )
            payload = {
                "opportunity": {
                    "id": opp.id,
                    "status": opp.status,
                    "presales_owner_user_id": opp.presales_owner_user_id,
                },
                "project": {"id": project.id, "project_code": project.project_code},
                "subject_id": subject.id,
                "changed": True,
            }
        payload["member"] = member_result
        return payload
    finally:
        session2.close()


def add_presales_viewer_member(
    *, actor: User, project_id: str, user_id: str
) -> dict[str, Any]:
    """把创业者加为项目 viewer 成员（复用 projects 成员原语，不自建谓词）。

    add_project_member 要求 actor 对项目 can_manage——转化执行人是
    平台 admin 且是项目 leader，满足。重复加入幂等（duplicate_project_member
    返回 changed=False）。
    """
    from fde_api.projects.service import ProjectServiceError, add_project_member

    try:
        return add_project_member(
            actor=actor,
            project_id=project_id,
            expected_version=_current_project_version(project_id),
            user_id=user_id,
            role="viewer",
        )
    except ProjectServiceError as error:
        if error.code == "duplicate_project_member":
            return {"user_id": user_id, "role": "viewer", "changed": False}
        raise ConversionServiceError(error.code, error.message, error.status) from None


def _current_project_version(project_id: str) -> int:
    from fde_api.extensions import db
    from fde_api.workbench.models import Project

    session = db.session()
    try:
        project = session.get(Project, project_id)
        return project.version if project is not None else 0
    finally:
        session.close()


__all__ = [
    "ConversionServiceError",
    "add_presales_viewer_member",
    "convert_opportunity_to_project",
    "find_subject_for_opportunity",
    "opportunity_subject_key",
]
