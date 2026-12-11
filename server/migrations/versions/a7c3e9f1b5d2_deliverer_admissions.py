"""交付者入池申请单（衔接方案 §11.12 决策 1A/2A，2026-12-11 拍板）。

链位：接 d5e8a2c4f7b1 之后，保持单头。

背景（A 席复核 2026-12-11）：``fde_engineer`` 授予与席位激活此前只靠
admin 手工动作（``users/service.py`` update_user / ``commercial``
activate_seat），无状态机、无审核留痕——交付者入池第①道门在代码里无建模。
本迁移新建 ``deliverer_admissions`` 表，把「申请 → 审核 → provisional
预备入池 → 首单验收 → 正式席位」建模成一条可追溯流程：

- 注册仍初始 viewer（registration INITIAL_ROLES 零变化）；
- 审核通过＝admin 同事务一次性显式授予角色 + 交付资格 + provisional 档案；
- provisional 期间只可人工指派（matching 排除 / claim 403 / 正式结算
  分配 409），首单验收后同事务落 seat_fee 台账 + 席位激活 + 转正。

additive-only：1 新表，存量行零变更。downgrade 逆序 drop。
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a7c3e9f1b5d2"
down_revision = "d5e8a2c4f7b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deliverer_admissions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="submitted"
        ),
        sa.Column("statement", sa.String(length=500), nullable=False),
        sa.Column("evidence_uri", sa.String(length=500), nullable=True),
        sa.Column("evidence_sha256", sa.String(length=64), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("review_evidence_uri", sa.String(length=500), nullable=True),
        sa.Column("review_evidence_sha256", sa.String(length=64), nullable=True),
        sa.Column("first_delivery_project_id", sa.String(length=36), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_deliverer_admissions_user",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_user_id"], ["users.id"],
            name="fk_deliverer_admissions_reviewed_by", ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["first_delivery_project_id"], ["projects.id"],
            name="fk_deliverer_admissions_first_project", ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "status IN ('submitted', 'rejected', 'withdrawn', 'provisional', 'activated')",
            name="ck_deliverer_admissions_status",
        ),
        sa.CheckConstraint(
            "evidence_uri IS NULL OR evidence_sha256 IS NOT NULL",
            name="ck_deliverer_admissions_evidence_pair",
        ),
        sa.CheckConstraint(
            "status NOT IN ('provisional', 'activated') OR reviewed_at IS NOT NULL",
            name="ck_deliverer_admissions_review_shape",
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR (decision_note IS NOT NULL AND decision_note <> '')",
            name="ck_deliverer_admissions_reject_note",
        ),
        sa.CheckConstraint(
            "status <> 'activated' OR "
            "(first_delivery_project_id IS NOT NULL AND activated_at IS NOT NULL)",
            name="ck_deliverer_admissions_activation_shape",
        ),
    )
    op.create_index(
        "uq_deliverer_admissions_in_flight",
        "deliverer_admissions",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('submitted', 'provisional')"),
    )
    op.create_index(
        "ix_deliverer_admissions_status",
        "deliverer_admissions",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index("ix_deliverer_admissions_status", table_name="deliverer_admissions")
    op.drop_index("uq_deliverer_admissions_in_flight", table_name="deliverer_admissions")
    op.drop_table("deliverer_admissions")
