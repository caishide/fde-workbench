"""G9 上线门「业务结果」必填列（2026-12-02 P1 拍板 S3 / fde-158 落码）。

链位：接 b9f2e6a4c8d1 之后，保持单头。

拍板口径：G9 上线门验收增加「业务结果」必填项——客户可用 / 已付费 / 愿推荐
三选一（value 闭集 client_usable / paid / willing_refer）。本迁移给 ``gates``
增一列可空 ``business_result`` + CHECK 闭集：

- 可空：历史已过门行/非 G9 行 NULL（存量零变更；读时兼容）；
- 必填校验在 ``gate_service.decide_gate``（仅 G9 的 pass/conditional_pass 要求，
  空白/非闭集 400 拒绝，fail 不要求）——DB CHECK 是第二道防线，不替代服务层闸；
- 不做回填：历史已过门行不补业务结果（不代填拍板事实）。

additive-only：1 新列可空＋1 CHECK，存量行逐位零变更。downgrade 逆序还原。
"""
import sqlalchemy as sa
from alembic import op

revision = "c7f1e4a9b2d6"
down_revision = "b9f2e6a4c8d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "gates",
        sa.Column("business_result", sa.String(length=20), nullable=True),
    )
    op.create_check_constraint(
        "ck_gates_business_result",
        "gates",
        "business_result IS NULL OR "
        "business_result IN ('client_usable', 'paid', 'willing_refer')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_gates_business_result", "gates", type_="check")
    op.drop_column("gates", "business_result")
