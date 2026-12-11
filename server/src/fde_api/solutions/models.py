from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from fde_api.workbench.models import Base, TimestampMixin, VersionedMixin, new_uuid


class ProjectSolution(Base, TimestampMixin, VersionedMixin):
    """Editable delivery design; linked opportunities remain independent identities."""

    __tablename__ = "project_solutions"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'archived')", name="ck_project_solutions_status"),
        CheckConstraint("version >= 1", name="ck_project_solutions_version"),
        # goal-d3（架构方案 §9 E3）：生成来源列化——此前骨架溯源藏在
        # source_json.kind；AI 不参与内容生成，'agent' 随 goal-d4 run 链启用。
        CheckConstraint("generated_by IN ('human', 'agent')", name="ck_project_solutions_generated_by"),
        # 客户确认三闸（与迁移 c4e8b2f6a9d3 同款）：方式闭集／三要素成套／依据成对
        CheckConstraint(
            "client_confirmation_method IS NULL OR "
            "client_confirmation_method IN ('verbal', 'written', 'meeting')",
            name="ck_project_solutions_client_confirmation_method",
        ),
        CheckConstraint(
            "client_confirmed_by IS NULL OR ("
            "client_confirmed_at IS NOT NULL "
            "AND client_confirmation_method IS NOT NULL)",
            name="ck_project_solutions_client_confirmation_triple",
        ),
        CheckConstraint(
            "client_confirmation_evidence_uri IS NULL OR "
            "client_confirmation_evidence_sha256 IS NOT NULL",
            name="ck_project_solutions_client_confirmation_evidence_pair",
        ),
        UniqueConstraint("project_id", "legacy_source_key", name="uq_project_solutions_legacy_source"),
        Index("ix_project_solutions_project_status", "project_id", "status"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    design_markdown: Mapped[str] = mapped_column(Text(), nullable=False, default="")
    deliverables: Mapped[str] = mapped_column(Text, nullable=False, default="")
    acceptance_criteria: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data_systems: Mapped[str] = mapped_column(Text, nullable=False, default="")
    schedule: Mapped[str] = mapped_column(Text, nullable=False, default="")
    risks_dependencies: Mapped[str] = mapped_column(Text, nullable=False, default="")
    business_category: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    legacy_source_key: Mapped[str | None] = mapped_column(String(100))
    source_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # —— goal-d3（架构方案 §9 E3）：生成来源四列（列级 ALTER，非新表）——
    generated_by: Mapped[str] = mapped_column(
        String(16), nullable=False, default="human", server_default="human"
    )
    agent_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="RESTRICT")
    )
    template_id: Mapped[str | None] = mapped_column(
        ForeignKey("industry_template_versions.id", ondelete="RESTRICT")
    )
    confidence: Mapped[float | None] = mapped_column(Float)
    # —— 衔接方案 §11.12 决策 4A（2026-12-11 拍板）：客户确认六列 ——
    # 「企业确认方案才派单」从文案要求落成可判定事实。全部可空：
    # 未确认不是错，是未发生（存量行零变更）。
    client_confirmed_by: Mapped[str | None] = mapped_column(
        String(120)
    )  # 客户侧确认人职务泛称（不填真实姓名，语义同 interview_minutes 三要素）
    client_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    client_confirmation_method: Mapped[str | None] = mapped_column(
        String(16)
    )  # 值域 verbal/written/meeting（CHECK 闭集）
    client_confirmed_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )  # 我方录人（拍板人 ≠ 执行人分离）
    client_confirmation_evidence_uri: Mapped[str | None] = mapped_column(String(500))
    client_confirmation_evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    opportunities: Mapped[list[ProjectSolutionOpportunity]] = relationship(
        back_populates="solution", cascade="all, delete-orphan", order_by="ProjectSolutionOpportunity.sort_order"
    )


class ProjectSolutionOpportunity(Base):
    """Many-to-many membership plus a user-reviewed opportunity snapshot."""

    __tablename__ = "project_solution_opportunities"
    solution_id: Mapped[str] = mapped_column(ForeignKey("project_solutions.id", ondelete="RESTRICT"), primary_key=True)
    opportunity_id: Mapped[str] = mapped_column(ForeignKey("project_research_subjects.id", ondelete="RESTRICT"), primary_key=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    solution: Mapped[ProjectSolution] = relationship(back_populates="opportunities")


class ProjectSolutionExport(Base, TimestampMixin):
    """One immutable SOW export per saved solution revision; repeated requests reuse it."""

    __tablename__ = "project_solution_exports"
    __table_args__ = (UniqueConstraint("solution_id", "solution_version", name="uq_project_solution_exports_revision"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    solution_id: Mapped[str] = mapped_column(ForeignKey("project_solutions.id", ondelete="RESTRICT"), nullable=False)
    solution_version: Mapped[int] = mapped_column(Integer, nullable=False)
    document_id: Mapped[str] = mapped_column(ForeignKey("project_documents.id", ondelete="RESTRICT"), nullable=False)
    document_version_id: Mapped[str] = mapped_column(ForeignKey("project_document_versions.id", ondelete="RESTRICT"), nullable=False)
