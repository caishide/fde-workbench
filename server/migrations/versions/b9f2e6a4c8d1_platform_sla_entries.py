"""平台侧动作 SLA 台账表（衔接方案包6 P1-7 运营升级台账，2026-12-12 拍板）。

链位：接 e6d4a8c2b7f1 之后，保持单头。

拍板口径：分层 SLA（前置审核类 1 个工作日／建包发布当日／争议受理 1 个
工作日／裁决 3 个工作日），实现方式＝**运营升级台账**（只记录
due_at/owner/escalated_at/completed_at 与超时事件，不假装系统自动审批，
不做定时任务自动流转）。

表语义：

- ``platform_sla_entries``：一行＝一次平台侧动作的 SLA 记录；
  status 闭集 open|completed|cancelled；completed_at 只在 completed 态
  （CHECK）；escalated_at 由运营人工超时处置落（系统不代落）；
- 关联指针 ``subject_id`` 不做 FK——动作面异构（商机/项目/交付包），
  台账是运营记录面不是关系层；
- tier 快照逐行存（``front_review``/``same_day``/``dispute_accept``/
  ``dispute_resolve``）——改档不影响在途行判定。

additive-only：1 新表，存量行零变更。downgrade 逆序还原。
"""
import sqlalchemy as sa
from alembic import op

revision = "b9f2e6a4c8d1"
down_revision = "e6d4a8c2b7f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_sla_entries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=60), nullable=False),
        sa.Column("tier", sa.String(length=30), nullable=False),
        sa.Column("subject_id", sa.String(length=36), nullable=False),
        sa.Column("owner_user_id", sa.String(length=36), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status", sa.String(length=20), nullable=False, server_default="open"
        ),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('open', 'completed', 'cancelled')",
            name="ck_platform_sla_entries_status",
        ),
        sa.CheckConstraint(
            "completed_at IS NULL OR status = 'completed'",
            name="ck_platform_sla_entries_completed_shape",
        ),
    )
    op.create_index(
        "ix_platform_sla_entries_status_due",
        "platform_sla_entries",
        ["status", "due_at"],
    )
    op.create_index(
        "ix_platform_sla_entries_owner",
        "platform_sla_entries",
        ["owner_user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_platform_sla_entries_owner", table_name="platform_sla_entries"
    )
    op.drop_index(
        "ix_platform_sla_entries_status_due", table_name="platform_sla_entries"
    )
    op.drop_table("platform_sla_entries")
