"""方案客户确认列（衔接方案 §11.12 决策 4A，2026-12-11 拍板）。

链位：接 a7c3e9f1b5d2 之后，保持单头。

背景：A 席复核 P1-8/P2-3——「企业确认方案才派单」目前只是文案要求，代码可
绕过（``dispatch/packages.py::create_package`` 不查客户确认，只查报价与
项目/方案同项目）。本迁移给 ``project_solutions`` 增六列，把「客户已确认
方案」落成可判定事实：

- ``client_confirmed_by``：客户侧确认人**职务泛称**（不填真实姓名，语义同
  ``interview_minutes`` 三要素）；
- ``client_confirmed_at`` / ``client_confirmation_method``：确认时刻 + 方式
  （值域 verbal/written/meeting）；
- ``client_confirmed_by_user_id``：**我方录人**（拍板人 ≠ 执行人分离——录
  确认的人 ≠ 客户本人）；
- ``client_confirmation_evidence_uri`` + ``_sha256``：依据指针 + 指纹
  （证据红线：原件不入库）。

三道 CHECK：方式值域闭集／三要素成套（有确认人必有时刻+方式）／依据成对。
全部可空——未确认不是错，是未发生（存量行零变更）。

additive-only：6 新列可空，存量行逐位零变更。downgrade 逆序还原。
"""
import sqlalchemy as sa
from alembic import op

revision = "c4e8b2f6a9d3"
down_revision = "a7c3e9f1b5d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_solutions",
        sa.Column("client_confirmed_by", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "project_solutions",
        sa.Column("client_confirmed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "project_solutions",
        sa.Column("client_confirmation_method", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "project_solutions",
        sa.Column("client_confirmed_by_user_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "project_solutions",
        sa.Column(
            "client_confirmation_evidence_uri", sa.String(length=500), nullable=True
        ),
    )
    op.add_column(
        "project_solutions",
        sa.Column(
            "client_confirmation_evidence_sha256", sa.String(length=64), nullable=True
        ),
    )
    op.create_foreign_key(
        "fk_project_solutions_client_confirmed_by",
        "project_solutions",
        "users",
        ["client_confirmed_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_project_solutions_client_confirmation_method",
        "project_solutions",
        "client_confirmation_method IS NULL OR "
        "client_confirmation_method IN ('verbal', 'written', 'meeting')",
    )
    op.create_check_constraint(
        "ck_project_solutions_client_confirmation_triple",
        "project_solutions",
        "client_confirmed_by IS NULL OR ("
        "client_confirmed_at IS NOT NULL "
        "AND client_confirmation_method IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_project_solutions_client_confirmation_evidence_pair",
        "project_solutions",
        "client_confirmation_evidence_uri IS NULL OR "
        "client_confirmation_evidence_sha256 IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_project_solutions_client_confirmation_evidence_pair",
        "project_solutions",
        type_="check",
    )
    op.drop_constraint(
        "ck_project_solutions_client_confirmation_triple",
        "project_solutions",
        type_="check",
    )
    op.drop_constraint(
        "ck_project_solutions_client_confirmation_method",
        "project_solutions",
        type_="check",
    )
    op.drop_constraint(
        "fk_project_solutions_client_confirmed_by",
        "project_solutions",
        type_="foreignkey",
    )
    op.drop_column("project_solutions", "client_confirmation_evidence_sha256")
    op.drop_column("project_solutions", "client_confirmation_evidence_uri")
    op.drop_column("project_solutions", "client_confirmed_by_user_id")
    op.drop_column("project_solutions", "client_confirmation_method")
    op.drop_column("project_solutions", "client_confirmed_at")
    op.drop_column("project_solutions", "client_confirmed_by")
