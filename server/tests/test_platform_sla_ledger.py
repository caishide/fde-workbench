"""平台侧 SLA 台账（衔接方案包6 P1-7；分层 SLA ＋ 运营升级台账）。

覆盖面：

- 分层换算：``sla_due_at`` 四档（前置审核 1 工作日／建包发布当日／
  争议受理 1／裁决 3）；工作日跳过周末；当日档 18:00 锚点；
- 台账行生命周期：open → completed（人工）／escalated 超时处置留痕；
- 超时判定读时现算（``is_overdue``）：completed 即不超时；无定时任务；
- 权限：admin 记录面（非 admin 403）；
- 路由三面：POST /sla-entries（开行）、POST /sla-entries/<id>/complete
  （完成/升级）、GET /sla-entries?status=overdue（超时清单）。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from conftest import INITIAL_PASSWORD
from fde_api.auth.models import User
from fde_api.auth.passwords import hash_password
from fde_api.auth.tokens import issue_access_token
from fde_api.commercial.sla_ledger import (
    PLATFORM_SLA_TIERS,
    PlatformSlaEntry,
    is_overdue,
    serialize_sla_entry,
    sla_due_at,
)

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


# ── 分层换算 ──────────────────────────────────────────────────────────


def test_sla_tiers_decided_values() -> None:
    """拍板值钉：前置审核 1 工作日／建包发布当日／争议受理 1／裁决 3。"""
    assert PLATFORM_SLA_TIERS["front_review"]["business_days"] == 1
    assert PLATFORM_SLA_TIERS["same_day"]["business_days"] == 0
    assert PLATFORM_SLA_TIERS["dispute_accept"]["business_days"] == 1
    assert PLATFORM_SLA_TIERS["dispute_resolve"]["business_days"] == 3
    # 动作→档位映射：八个平台动作全覆盖
    for action in (
        "enterprise_confirm",
        "attribution_confirm",
        "protection_set",
        "presales_assign",
        "package_create",
        "package_publish",
        "dispute_accept",
        "dispute_resolve",
    ):
        tier, _due = sla_due_at(action)
        assert tier in PLATFORM_SLA_TIERS, action


def test_sla_due_at_skips_weekend() -> None:
    """1 工作日档：周五发起 → 下周一到期（跳过周末）。"""
    # 2026-12-11 是周五；1 工作日 → 2026-12-14 周一
    tier, due = sla_due_at("enterprise_confirm", datetime(2026, 12, 11, 10, 0, tzinfo=UTC))
    assert tier == "front_review"
    assert due.date().isoformat() == "2026-12-14"
    assert due.weekday() == 0  # 周一


def test_sla_same_day_is_same_day_anchor() -> None:
    """当日档：上午发起 → 当日 18:00；傍晚发起 → 次日 18:00。"""
    tier, due = sla_due_at("package_publish", datetime(2026, 12, 14, 9, 0, tzinfo=UTC))
    assert tier == "same_day"
    assert due.date().isoformat() == "2026-12-14"
    assert due.hour == 18
    tier2, due2 = sla_due_at("package_create", datetime(2026, 12, 14, 19, 0, tzinfo=UTC))
    assert tier2 == "same_day"
    assert due2.date().isoformat() == "2026-12-15"  # 已过 18:00 → 次日锚点


def test_sla_dispute_resolve_three_business_days() -> None:
    """裁决 3 工作日：周三发起 → 下周一到期（跳过周末）。"""
    _tier, due = sla_due_at("dispute_resolve", datetime(2026, 12, 9, 10, 0, tzinfo=UTC))
    assert due.date().isoformat() == "2026-12-14"  # 周三+3 工作日=下周一


def test_unknown_action_rejected() -> None:
    """档外动作 400 形态（ValueError），路由层转 unknown_sla_action。"""
    with pytest.raises(ValueError):
        sla_due_at("not_a_real_action")


# ── 超时判定 ──────────────────────────────────────────────────────────


def test_is_overdue_read_time_semantics() -> None:
    """completed 即不超时；未完成过 due_at 即超时（读时现算）。"""
    due = datetime(2026, 12, 14, 18, 0, tzinfo=UTC)
    assert is_overdue(due_at=due, completed_at=None, now=datetime(2026, 12, 14, 17, 0, tzinfo=UTC)) is False
    assert is_overdue(due_at=due, completed_at=None, now=datetime(2026, 12, 14, 19, 0, tzinfo=UTC)) is True
    # 完成了但超期完成 → 不算超时（结果态优先）
    assert is_overdue(
        due_at=due,
        completed_at=datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
        now=datetime(2026, 12, 15, 11, 0, tzinfo=UTC),
    ) is False


# ── 服务层（admin 记录面） ────────────────────────────────────────────


def test_open_and_complete_entry(db_session):
    """admin 开行 → due_at 按档换算 → 人工完成回填 completed_at。"""
    from fde_api.commercial.sla_ledger import complete_sla_entry, open_sla_entry

    admin = _user("sla.admin")
    owner = _user("sla.owner", role="project_lead")
    db_session.add_all([admin, owner])
    db_session.commit()
    entry = open_sla_entry(
        db_session,
        actor=admin,
        action="attribution_confirm",
        subject_id=uuid4().hex,
        owner=owner,
        started_at=datetime(2026, 12, 11, 10, 0, tzinfo=UTC),
    )
    db_session.flush()
    assert entry.tier == "front_review"
    assert entry.due_at.date().isoformat() == "2026-12-14"  # 周五→周一
    # 冻结 now 在 due 之前（日期腐烂修复：此前用真实时钟，2026-12-14 之后 ref 必红）
    data = serialize_sla_entry(entry, now=datetime(2026, 12, 13, 10, 0, tzinfo=UTC))
    assert data["status"] == "open"
    assert data["overdue"] is False
    done = complete_sla_entry(db_session, actor=admin, entry_id=entry.id)
    db_session.flush()
    assert done.status == "completed"
    assert done.completed_at is not None


def test_non_admin_cannot_open(db_session):
    """非 admin 开行 PermissionError（路由转 403）。"""
    from fde_api.commercial.sla_ledger import open_sla_entry

    admin = _user("sla.admin2")
    founder = _user("sla.founder", role="fde_engineer")
    db_session.add_all([admin, founder])
    db_session.commit()
    with pytest.raises(PermissionError):
        open_sla_entry(
            db_session,
            actor=founder,
            action="attribution_confirm",
            subject_id=uuid4().hex,
            owner=founder,
        )


def test_escalation_leaves_trace(db_session):
    """升级处置：escalated=true 落 escalated_at（超时人工处置留痕）。"""
    from fde_api.commercial.sla_ledger import complete_sla_entry, open_sla_entry

    admin = _user("sla.admin3")
    owner = _user("sla.owner3", role="project_lead")
    db_session.add_all([admin, owner])
    db_session.commit()
    entry = open_sla_entry(
        db_session,
        actor=admin,
        action="dispute_resolve",
        subject_id=uuid4().hex,
        owner=owner,
        started_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
    )
    db_session.flush()
    assert entry.status == "open"
    done = complete_sla_entry(db_session, actor=admin, entry_id=entry.id, escalated=True)
    db_session.flush()
    assert done.escalated_at is not None
    assert done.status == "completed"


def test_completed_shape_check(db_session):
    """CHECK：completed_at 非空必须 status='completed'（DB 层硬闸）。"""
    from sqlalchemy.exc import IntegrityError

    entry = PlatformSlaEntry(
        action="package_publish",
        tier="same_day",
        subject_id=uuid4().hex,
        owner_user_id=uuid4().hex,
        started_at=datetime.now(UTC),
        due_at=datetime.now(UTC) + timedelta(hours=4),
        completed_at=datetime.now(UTC),  # 违例：status 还是 open
        status="open",
    )
    db_session.add(entry)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


# ── 路由面 ────────────────────────────────────────────────────────────


@pytest.fixture()
def sla_context(client, db_session, settings):
    admin = _user("sla.route.admin")
    owner = _user("sla.route.owner", role="project_lead")
    db_session.add_all([admin, owner])
    db_session.commit()
    return {
        "admin": admin,
        "owner": owner,
        "settings": settings,
        "db_session": db_session,
    }


def _headers(user: User, settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_access_token(user, settings)}"}


def test_sla_routes_crud_roundtrip(client, sla_context):
    """开行 201 → 清单可见 → 完成 200 → overdue 清单不再含该行。"""
    admin, owner, settings = (
        sla_context["admin"],
        sla_context["owner"],
        sla_context["settings"],
    )
    hdrs = _headers(admin, settings)
    created = client.post(
        "/api/v1/admin/commercial/sla-entries",
        json={
            "action": "presales_assign",
            "subject_id": uuid4().hex,
            "owner_user_id": owner.id,
        },
        headers=hdrs,
    )
    assert created.status_code == 201, created.get_json()
    entry_id = created.get_json()["data"]["id"]
    listing = client.get("/api/v1/admin/commercial/sla-entries", headers=hdrs)
    assert listing.status_code == 200
    assert any(item["id"] == entry_id for item in listing.get_json()["data"]["items"])
    completed = client.post(
        f"/api/v1/admin/commercial/sla-entries/{entry_id}/complete",
        json={},
        headers=hdrs,
    )
    assert completed.status_code == 200
    assert completed.get_json()["data"]["status"] == "completed"
    overdue = client.get(
        "/api/v1/admin/commercial/sla-entries?status=overdue", headers=hdrs
    )
    assert overdue.status_code == 200
    assert all(item["id"] != entry_id for item in overdue.get_json()["data"]["items"])


def test_sla_routes_require_admin(client, sla_context):
    """非 admin：读面 403 / 完成面 403（记录面整体 admin-only）。"""
    founder = _user("sla.route.founder", role="fde_engineer")
    sla_context["db_session"].add(founder)
    sla_context["db_session"].commit()
    hdrs = _headers(founder, sla_context["settings"])
    listing = client.get("/api/v1/admin/commercial/sla-entries", headers=hdrs)
    assert listing.status_code in (401, 403)
    created = client.post(
        "/api/v1/admin/commercial/sla-entries",
        json={
            "action": "presales_assign",
            "subject_id": uuid4().hex,
            "owner_user_id": founder.id,
        },
        headers=hdrs,
    )
    assert created.status_code in (401, 403)
