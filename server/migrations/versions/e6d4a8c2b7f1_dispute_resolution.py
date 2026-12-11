"""商机争议裁决解冻列（衔接方案包4 B-2 单向门修复，2026-12-12）。

链位：接 c4e8b2f6a9d3 之后，保持单头。

背景（FDE企业访谈评审 B-2）：``commercial_opportunities.status`` 的全部
赋值点中没有任何一处从 ``disputed`` 回到 ``attribution_confirmed`` ⇒
一旦发起争议商机永久冻结，``dispute_handling`` 规则位等于「永久冻结
开关」。包4 新增 ``resolve_dispute`` 裁决解冻动作（admin + 密码 + 裁决
材料指针/指纹），本迁移补 ``dispute_resolved_at`` 单列承载解冻时刻。

additive-only：1 新列可空，存量行逐位零变更。downgrade 逆序还原。
"""
import sqlalchemy as sa
from alembic import op

revision = "e6d4a8c2b7f1"
down_revision = "c4e8b2f6a9d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "commercial_opportunities",
        sa.Column("dispute_resolved_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("commercial_opportunities", "dispute_resolved_at")
