"""G9 业务效果量化列（2026-12-23 OWNER 拍板，对齐改造清单 P0-2 最小实现）。

链位：接 c7f1e4a9b2d6 之后，保持单头。

拍板口径：协议 v0 Q1–Q3 通过（2026-12-23「待拍板都按建议处理」），G9 上线门在
既有「业务结果三选一」之外增可选量化通道——decide 提交面 ``effect_metric``
块：有则算 ``uplift_bounded``、无 oracle 合法 ``insufficient_data``、不提交
不定罪不阻断。

本迁移给 ``gates`` 增 5 列可空 + 1 CHECK：

- ``effect_oracle_uri`` / ``effect_oracle_sha256``：量化口径来源指针+指纹
  （数值原件不落库——B#25：评测真相/参考解不入库，原件走 project_evidence）；
- ``effect_window_note``：观察窗口说明（per-project，随 G7 成功标准口径）；
- ``effect_metric_status`` + ``effect_metric_json``：计算结果（scored /
  insufficient_data 闭集）与 result 载荷（比率/引擎版本/口径），可空=历史行
  与未提交量化块的行（读时兼容）；
- 服务层闸在 ``gate_service.decide_gate``（仅 G9 pass/conditional_pass 可
  携带，malformed fail-closed 400）——DB CHECK 是第二道防线。

additive-only：存量行逐位零变更。downgrade 逆序还原。
"""
import sqlalchemy as sa
from alembic import op

revision = "e2a9c4f6b8d1"
down_revision = "c7f1e4a9b2d6"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("gates", sa.Column("effect_oracle_uri", sa.String(length=500), nullable=True))
    op.add_column("gates", sa.Column("effect_oracle_sha256", sa.String(length=64), nullable=True))
    op.add_column("gates", sa.Column("effect_window_note", sa.String(length=200), nullable=True))
    op.add_column("gates", sa.Column("effect_metric_status", sa.String(length=20), nullable=True))
    op.add_column("gates", sa.Column("effect_metric_json", sa.JSON(), nullable=True))
    op.create_check_constraint(
        "ck_gates_effect_metric_status",
        "gates",
        "effect_metric_status IS NULL OR "
        "effect_metric_status IN ('scored', 'insufficient_data')",
    )

def downgrade() -> None:
    op.drop_constraint("ck_gates_effect_metric_status", "gates", type_="check")
    op.drop_column("gates", "effect_metric_json")
    op.drop_column("gates", "effect_metric_status")
    op.drop_column("gates", "effect_window_note")
    op.drop_column("gates", "effect_oracle_sha256")
    op.drop_column("gates", "effect_oracle_uri")
