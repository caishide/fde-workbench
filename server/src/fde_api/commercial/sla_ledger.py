"""平台侧动作 SLA 台账（衔接方案包6 P1-7；分层 SLA ＋ 运营升级台账，2026-12-12 拍板）。

拍板口径（评审 A 席/补充-3/任务 5 拍板）：

- **分层 SLA**：前置审核类（企业确认/归属确认/设保护期/售前指派）1 个
  工作日内；已满足前置的建包/发布**当日**处理；争议受理 1 个工作日、
  裁决 3 个工作日。超时进入升级台账（escalated）。
- **运营升级台账**（A 选项）：只**记录** due_at/owner/escalation_at/
  completed_at 与超时事件——**不把 SLA 假装成系统自动审批**（B 选项
  「系统自动超时流转」依赖后台任务、授权边界与失败回收，当前阶段过重，
  拍板不采用）。
- **数值属运营口径**：各档工作日数落常量（``PLATFORM_SLA_TIERS``），
  调整走配置不改代码语义；台账逐行带 tier 快照（改档不影响在途行判定）。

红线边界：

- 台账是**人工运营动作的记录面**，不驱动任何自动状态迁移；
- 记录人＝admin（``_require_admin`` 同款角色闸）；
- 超时判定读时现算（``now > due_at ∧ completed_at IS NULL``），无定时任务。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from fde_api.auth.models import User, UTCDateTime
from fde_api.projects.events import record_event
from fde_api.workbench.models import Base, TimestampMixin, new_uuid
from sqlalchemy import CheckConstraint, Index, String
from sqlalchemy.orm import Mapped, mapped_column

# 分层 SLA 档位（拍板值；单位＝自然日口径的「工作日」在台账行以
# business_days 承载，读侧换算展示；配置调整不改在途行快照）
PLATFORM_SLA_TIERS: dict[str, dict[str, Any]] = {
    "front_review": {  # 前置审核类：企业确认/归属确认/设保护期/售前指派
        "business_days": 1,
        "actions": (
            "enterprise_confirm",
            "attribution_confirm",
            "protection_set",
            "presales_assign",
        ),
    },
    "same_day": {  # 已满足前置的建包/发布：当日处理
        "business_days": 0,
        "actions": ("package_create", "package_publish"),
    },
    "dispute_accept": {  # 争议受理
        "business_days": 1,
        "actions": ("dispute_accept",),
    },
    "dispute_resolve": {  # 争议裁决
        "business_days": 3,
        "actions": ("dispute_resolve",),
    },
}

_ACTION_TIER_INDEX: dict[str, str] = {
    action: tier
    for tier, spec in PLATFORM_SLA_TIERS.items()
    for action in spec["actions"]
}

_SLA_LEDGER_STATUSES = ("open", "completed", "cancelled")


def sla_due_at(
    action: str, started_at: datetime | None = None
) -> tuple[str, datetime]:
    """动作 → (tier, due_at)：分层 SLA 的唯一换算点（行上另存 tier 快照）。

    「N 个工作日」的朴素换算：跳过周六周日（不含起点）。0 工作日＝当日
    18:00（同一自然日内）。精确法定节假日调休不在系统内建模（运营口径，
    台账行可人工改 due_at 并留事件）。
    """
    tier = _ACTION_TIER_INDEX.get(action)
    if tier is None:
        raise ValueError(f"unknown sla action: {action}")
    days = int(PLATFORM_SLA_TIERS[tier]["business_days"])
    start = started_at or datetime.now(timezone.utc)
    if days == 0:
        # 当日档：截至当日 18:00 UTC（运营口径的「当日」锚点）
        due = start.replace(hour=18, minute=0, second=0, microsecond=0)
        if due < start:
            due += timedelta(days=1)
        return tier, due
    due = start
    added = 0
    while added < days:
        due += timedelta(days=1)
        if due.weekday() < 5:  # 周一–周五
            added += 1
    return tier, due


def is_overdue(
    *, due_at: datetime, completed_at: datetime | None, now: datetime | None = None
) -> bool:
    """读时现算超时判定（无定时任务；completed 即不再超时）。"""
    if completed_at is not None:
        return False
    moment = now or datetime.now(timezone.utc)
    return moment > due_at


class PlatformSlaEntry(Base, TimestampMixin):
    """平台侧动作 SLA 台账行（运营升级台账；零自动流转）。

    生命周期：open（记录 due_at）→ completed（人工完成时回填）／cancelled
    （动作取消时关闭）；escalated_at 由运营超时处置时人工落（系统不代落
    ——超时判定读时现算，升级是**人工处置**动作不是定时任务）。
    """

    __tablename__ = "platform_sla_entries"
    __table_args__ = (
        CheckConstraint(
            f"status IN {_SLA_LEDGER_STATUSES!r}",
            name="ck_platform_sla_entries_status",
        ),
        CheckConstraint(
            "completed_at IS NULL OR status = 'completed'",
            name="ck_platform_sla_entries_completed_shape",
        ),
        Index("ix_platform_sla_entries_status_due", "status", "due_at"),
        Index("ix_platform_sla_entries_owner", "owner_user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    tier: Mapped[str] = mapped_column(String(30), nullable=False)
    # 关联指针（商机/项目/交付包 id，按动作各异；台账不做 FK——动作面异构）
    subject_id: Mapped[str] = mapped_column(String(36), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(
        String(36), nullable=False
    )  # 责任人（平台侧运营）
    started_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    escalated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", server_default="open"
    )
    note: Mapped[str | None] = mapped_column(String(500))


def serialize_sla_entry(
    entry: PlatformSlaEntry, *, now: datetime | None = None
) -> dict[str, Any]:
    """台账读面投影：超时判定读时现算（overdue 不落列）；now 供调用/测试注入冻结时刻。"""
    return {
        "id": entry.id,
        "action": entry.action,
        "tier": entry.tier,
        "subject_id": entry.subject_id,
        "owner_user_id": entry.owner_user_id,
        "started_at": entry.started_at.isoformat() if entry.started_at else None,
        "due_at": entry.due_at.isoformat() if entry.due_at else None,
        "completed_at": entry.completed_at.isoformat() if entry.completed_at else None,
        "escalated_at": entry.escalated_at.isoformat() if entry.escalated_at else None,
        "status": entry.status,
        "overdue": is_overdue(
            due_at=entry.due_at, completed_at=entry.completed_at, now=now
        ),
        "note": entry.note,
    }


def open_sla_entry(
    session: Session,
    *,
    actor: User,
    action: str,
    subject_id: str,
    owner: User,
    started_at: datetime | None = None,
    note: str | None = None,
) -> PlatformSlaEntry:
    """开一张 SLA 台账行（动作发生时由调用方顺手记账；不强制——台账是
    运营记录面不是业务闸，漏记不阻断业务，但运营复盘可见）。"""
    if actor.role != "admin":
        raise PermissionError("sla_ledger_admin_required")
    tier, due = sla_due_at(action, started_at)
    entry = PlatformSlaEntry(
        action=action,
        tier=tier,
        subject_id=subject_id,
        owner_user_id=owner.id,
        started_at=started_at or datetime.now(timezone.utc),
        due_at=due,
        note=(note[:500] if note else None),
    )
    session.add(entry)
    session.flush()
    record_event(
        session,
        actor,
        "platform_sla_opened",
        actor,
        {
            "sla_entry_id": entry.id,
            "action": action,
            "tier": tier,
            "subject_id": subject_id,
            "owner_user_id": owner.id,
            "due_at": due.isoformat(),
        },
    )
    return entry


def complete_sla_entry(
    session: Session,
    *,
    actor: User,
    entry_id: str,
    escalated: bool = False,
    note: str | None = None,
) -> PlatformSlaEntry:
    """人工完成/升级处置（运营动作；升级＝落 escalated_at 留痕）。"""
    if actor.role != "admin":
        raise PermissionError("sla_ledger_admin_required")
    entry = session.get(PlatformSlaEntry, entry_id)
    if entry is None:
        raise LookupError("sla_entry_not_found")
    if entry.status != "open":
        raise ValueError("sla_entry_not_open")
    now = datetime.now(timezone.utc)
    if escalated:
        entry.escalated_at = now
        record_event(
            session,
            actor,
            "platform_sla_escalated",
            actor,
            {
                "sla_entry_id": entry.id,
                "action": entry.action,
                "subject_id": entry.subject_id,
                "overdue": is_overdue(due_at=entry.due_at, completed_at=None, now=now),
            },
        )
    entry.completed_at = now
    entry.status = "completed"
    if note:
        entry.note = note[:500]
    record_event(
        session,
        actor,
        "platform_sla_completed",
        actor,
        {
            "sla_entry_id": entry.id,
            "action": entry.action,
            "subject_id": entry.subject_id,
            "overdue": is_overdue(due_at=entry.due_at, completed_at=entry.completed_at, now=now),
        },
    )
    return entry


def list_overdue_entries(session: Session) -> list[PlatformSlaEntry]:
    """超时未完成清单（读面；无定时任务，运营随查随算）。"""
    now = datetime.now(timezone.utc)
    rows = session.scalars(
        select(PlatformSlaEntry).where(
            PlatformSlaEntry.status == "open",
            PlatformSlaEntry.due_at < now,
        )
    ).all()
    return list(rows)


__all__ = [
    "PLATFORM_SLA_TIERS",
    "PlatformSlaEntry",
    "complete_sla_entry",
    "is_overdue",
    "list_overdue_entries",
    "open_sla_entry",
    "serialize_sla_entry",
    "sla_due_at",
]
