"""dispatch 模型：交付包派单态 + 派单 offer 留痕 + 供给池档案 + 规则版本 + 结算
（设计 §2/§3/§6/§7/§8.2）。

goal-r1（P0-6）落 delivery_packages / dispatch_offers 骨架；goal-r2（P0-3/P0-4/
P0-8）补 fde_profiles / fde_level_evidence / dispatch_rule_versions /
delivery_settlements。发布/快照冻结（§2.3）、匹配算法（§4）、offer 服务（§6）
随 P0-1/P1-1/P1-2 后续轮次进同一包（§8.6），不在本文件预埋半成品逻辑。

字段来源：设计 §2.2 映射表「新增」行 + §3.2 档案表 + §7.2 结算表 + §8.2 约束清单。
席位口径：delivery_packages 四席位是执行席位 seat_lead/delivery/consult/qa
（§2.4「包 × 角色」的合同事实），与 delivery_settlements 的商务四席位
platform/region/city/delivery（§7.2）不同名不同义，落库不得混用。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from fde_api.auth.models import UTCDateTime
from fde_api.workbench.models import Base, TimestampMixin, VersionedMixin, new_uuid

#: 行来源闭集（Ecosystem OS M2 验收第 9 条：运营简报区分真实、模拟和演练
#: 数据；2026-11-24 OWNER 交互式拍板立项补标记）。 ``real`` ＝ 真实经营行
#: （缺省）；``simulated`` ＝ 派单仿真器/训练场造的行；``drill`` ＝ 演练/
#: 机制验证造蜂（E2E 贯通、P0 写入演练、GUI 回归等**经真实 API** 造的行——
#: 由造蜂方在创建载荷显式声明）。派单 offer 不设本列：offer 严格从属于交付
#: 包，来源经 ``package_id`` 传导（简报漏斗 join 包取 origin），两处独立可标
#: 反而制造不一致面。
DATA_ORIGINS = ("drill", "real", "simulated")


class DeliveryPackage(Base, TimestampMixin):
    """交付包派单态（§2.1：方案正文留在 project_solutions，本表只存派单态）。"""

    __tablename__ = "delivery_packages"
    __table_args__ = (
        UniqueConstraint("package_code", name="uq_delivery_packages_package_code"),
        # §2.3 规则 3：版本对 = (project_id, dispatch_round)
        UniqueConstraint(
            "project_id", "dispatch_round", name="uq_delivery_packages_project_round"
        ),
        CheckConstraint(
            "dispatch_mode IN ('assign', 'claim')",
            name="ck_delivery_packages_dispatch_mode",
        ),
        CheckConstraint(
            "dispatch_status IN ('draft', 'published', 'offered', 'assigned', "
            "'accepted', 'rejected', 'expired', 'withdrawn')",
            name="ck_delivery_packages_dispatch_status",
        ),
        # §4.7 扩圈序列 25→50→100→全城；0 = 全城哨兵值（§8.2 注释即契约）
        CheckConstraint(
            "redispatch_radius_km IN (25, 50, 100, 0)",
            name="ck_delivery_packages_redispatch_radius",
        ),
        CheckConstraint(
            "sow_type IS NULL OR sow_type IN ('a', 'b', 'c', 'd')",
            name="ck_delivery_packages_sow_type",
        ),
        CheckConstraint(
            "required_level IS NULL OR required_level IN ('L1', 'L2', 'L3', 'L4')",
            name="ck_delivery_packages_required_level",
        ),
        CheckConstraint(
            "difficulty IS NULL OR difficulty IN ('low', 'medium', 'high')",
            name="ck_delivery_packages_difficulty",
        ),
        # M2 验收第 9 条：行来源闭集（真实/模拟/演练；见模块头 DATA_ORIGINS）
        CheckConstraint(
            f"data_origin IN {DATA_ORIGINS!r}",
            name="ck_delivery_packages_data_origin",
        ),
        # §6.4 开闸统计口径按 published 包数计数，状态列单查
        Index("ix_delivery_packages_status", "dispatch_status"),
    )

    # §2.2：package_id 直接引用 ProjectSolution.id（不另造 uuid），solution_id 再挂 FK
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    solution_id: Mapped[str] = mapped_column(
        ForeignKey("project_solutions.id", ondelete="RESTRICT"), nullable=False
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False
    )
    # 展示码（§9.2 交付包字段白名单第 1 项）；生成规则随发布服务（P0-1）落位
    package_code: Mapped[str] = mapped_column(String(20), nullable=False)
    quote_id: Mapped[str | None] = mapped_column(ForeignKey("quotes.id", ondelete="RESTRICT"))
    sow_type: Mapped[str | None] = mapped_column(String(1))
    # §2.3：发布时计算一次即冻结；撤回→改→重发才是新哈希 + dispatch_round 递增
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    dispatch_mode: Mapped[str] = mapped_column(
        String(10), nullable=False, default="assign", server_default="assign"
    )
    dispatch_status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="draft", server_default="draft"
    )
    # M2 验收第 9 条：行来源（缺省 real；仿真器显式写 simulated；造蜂方经
    # 创建载荷显式声明 drill——缺省 real 即「未声明视为真实」，声明义务在
    # 造蜂方，见 DATA_ORIGINS 注释）
    data_origin: Mapped[str] = mapped_column(
        String(12), nullable=False, default="real", server_default="real"
    )
    dispatch_round: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    allow_competitive_claim: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # §6.2 时间常数唯一权威表：响应窗默认 24h（可按包覆盖）
    response_window_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=24, server_default="24"
    )
    redispatch_radius_km: Mapped[int] = mapped_column(
        Integer, nullable=False, default=25, server_default="25"
    )
    # §4.5：由 Quote 系数推导（tier 基档 + 任一因子触发最多上调一级），人工覆盖须留痕
    required_level: Mapped[str | None] = mapped_column(String(2))
    required_modules: Mapped[list[Any] | None] = mapped_column(JSON)
    required_industry: Mapped[str | None] = mapped_column(String(64))
    # §4.6（**F 线 T5 就近硬闸加固**）：onsite_required 三态语义——
    #   None ＝ **未设置**（新建包默认落 NULL）⇒ 读侧兜底按「FDE 交付项目
    #   默认到场型」判 True（方案文本漏写关键词不再让同城硬闸整体失效）；
    #   True  ＝ 显式到场型；False ＝ **仅此一种情况**是纯远程型（显式标记）。
    #   旧版四关键词派生降级为「字段为空时的兜底」（发布时落库，见
    #   ``packages.resolve_onsite_required``）——存量行已按旧语义回填，
    #   行为零变更。**权重（stage_b_weights 40/30/20/10）本轮不动。**
    onsite_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    onsite_visits: Mapped[int | None] = mapped_column(Integer)
    # §9.2 显示义务：交付方席位 40% 对应金额——发布时按当时报价快照物化冻结
    # （交付包 API 禁 join quotes，§9.2 纪律①，金额只能来自本列；goal-r3 留注⑥）
    delivery_seat_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    published_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    accepted_user_id: Mapped[str |None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # 四席位 = 执行席位（§2.4 理由一：席位是「包 × 角色」的合同事实，不挂项目）
    seat_lead: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    seat_delivery: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    seat_consult: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    seat_qa: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # D2 裁决三（PRD §6.3）：接单人显式声明「智能体协同」——声明后才启用
    # T1–T6 评审强制门与溯源联动；不声明 = 纯人工交付（v0.2.0 行为）。
    # 不是状态机的态：声明只落本列 + OperationEvent 留痕，TRANSITIONS 零改动。
    agent_assisted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # O-4 订单难度三档（PRD §6.4）：发布时平台侧定档冻结；start_run 按
    # low→standard / medium→high 映射自动带入 run.difficulty（T4 免手报）；
    # high=不派发给智能体（协同声明前置禁入）。
    difficulty: Mapped[str | None] = mapped_column(String(8))


# 旧派生规则的四关键词（现场／到场／驻场／驻点）——**F 线 T5 后降级为兜底**。
# 旧形态下 onsite_required 由此派生 ⇒ 方案文本漏写即同城硬闸整体失效
# （ADR-011 §5-D）；新形态下它只回答「字段为空（未设置）时兜底成什么」。
_ONSITE_KEYWORDS = ("现场", "到场", "驻场", "驻点")


def resolve_onsite_required(
    package: DeliveryPackage, *, schedule: str | None = None
) -> bool:
    """到场型判定的**唯一权威原语**（F 线 T5 就近硬闸加固，ADR-011 §5-D）。

    三态语义：

    - ``package.onsite_required is not None``（已设置）⇒ 显式值，
      **原样采用**（``False`` 是纯远程型的唯一来源，不得被任何派生改写）。
    - ``package.onsite_required is None``（未设置）⇒ **True**——
      「FDE 交付项目默认到场型」。

    ``schedule`` 参数的作用**仅是历史语义的兜底**：当关键词**命中**时
    确认「到场型」（与旧派生一致）；**未命中**时**不**据此判为纯远程——
    否则「方案文本漏写关键词」又会让硬闸整体失效，正是本轮要修的缺陷。
    未命中 ⇒ 仍按默认到场型（True）。

    本原语放在 ``models.py``（零 dispatch 内部依赖）而非 ``packages.py``
    ——后者被 ``access.py`` 反向依赖，放这里会成环。读侧（matching／
    simulator／access）一律走本函数，避免各处各写一套判定而产生口径漂移。
    **权重与地理分档逻辑不在本函数内**（stage_b_weights 本轮不动）。
    """
    if package.onsite_required is not None:
        return bool(package.onsite_required)
    if schedule is not None and any(
        keyword in (schedule or "") for keyword in _ONSITE_KEYWORDS
    ):
        return True
    return True


class DispatchOffer(Base, TimestampMixin, VersionedMixin):
    """派单/抢单全量留痕（§6；一包 × 一轮 × 一候选人一行）。

    乐观锁：接单/中签/确认走 VersionedMixin.version 比对，冲突 409
    stale_version（§6.3，沿用本仓 32 模型已泛化模式，禁分布式锁）。
    """

    __tablename__ = "dispatch_offers"
    __table_args__ = (
        UniqueConstraint(
            "package_id",
            "dispatch_round",
            "candidate_user_id",
            name="uq_dispatch_offers_package_round_candidate",
        ),
        CheckConstraint(
            "status IN ('offered', 'accepted', 'rejected', 'declined', "
            "'transferred', 'expired')",
            name="ck_dispatch_offers_status",
        ),
        Index("ix_dispatch_offers_candidate", "candidate_user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    package_id: Mapped[str] = mapped_column(
        ForeignKey("delivery_packages.id", ondelete="RESTRICT"), nullable=False
    )
    dispatch_round: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    candidate_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="offered", server_default="offered"
    )
    # §4.8 输出契约：Top3 + match_breakdown 结构化明细；rule_version 指向
    # 当时版权本（P0-8 判据：版本切换后旧 offer 仍指旧版权本）
    match_breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # §6.2：评估窗/响应窗起算时刻（服务逻辑 P1-1 落位）
    offered_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    responded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class PackageAccess(Base, TimestampMixin):
    """跨主体只读授权——「第三语义」（§9.1/§9.2，P0-2）。

    独立于 project_access（项目内协作）与 admin（平台全局）：只有被授权的
    交付方才能看到对应交付包。不复用 Project.members（语义不同，§1.2 边界二）。
    可撤销（revoked_at）；接单后按 §9.3 升级为正式项目成员（member）。
    """

    __tablename__ = "package_access"
    __table_args__ = (
        UniqueConstraint(
            "package_id", "user_id", "role", name="uq_package_access_package_user_role"
        ),
        CheckConstraint(
            "role IN ('lead', 'seller', 'delivery', 'audit')",
            name="ck_package_access_role",
        ),
        Index("ix_package_access_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    package_id: Mapped[str] = mapped_column(
        ForeignKey("delivery_packages.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    granted_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class FdeProfile(Base, TimestampMixin):
    """供给池能力档案（§3.2：等级是标量，四大子能力域是四个独立评分轴）。

    一人一档案（PK=user_id）。等级核验走 fde_level_evidence 证据链（§3.3），
    四域分数只用于等级晋级的评定维度，不进 Stage B 排序（§3.2 合规理由）。
    """

    __tablename__ = "fde_profiles"
    __table_args__ = (
        CheckConstraint(
            "level IS NULL OR level IN ('L1', 'L2', 'L3', 'L4')",
            name="ck_fde_profiles_level",
        ),
        CheckConstraint(
            "biz_cognition_score BETWEEN 0 AND 5",
            name="ck_fde_profiles_biz_cognition",
        ),
        CheckConstraint(
            "scenario_eng_score BETWEEN 0 AND 5", name="ck_fde_profiles_scenario_eng"
        ),
        CheckConstraint("ai_tech_score BETWEEN 0 AND 5", name="ck_fde_profiles_ai_tech"),
        CheckConstraint(
            "delivery_assure_score BETWEEN 0 AND 5",
            name="ck_fde_profiles_delivery_assure",
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'suspended')",
            name="ck_fde_profiles_status",
        ),
        # M2 验收第 9 条：行来源闭集（真实注册 real／仿真器 simulated）
        CheckConstraint(
            f"data_origin IN {DATA_ORIGINS!r}",
            name="ck_fde_profiles_data_origin",
        ),
    )

    # 一人一档案（§8.2：PK user_id）
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # NULL = 未定级（注册 pending 期）；核验后按 §3.3 证据链定级
    level: Mapped[str | None] = mapped_column(String(4))
    level_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # 当前等级所依据的证据记录（§3.2）
    level_evidence_id: Mapped[str | None] = mapped_column(
        ForeignKey("fde_level_evidence.id", ondelete="SET NULL")
    )
    # 四大子能力域（§3.2：等级 = 四域「短板决定」映射，不做加权平均）
    biz_cognition_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    scenario_eng_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    ai_tech_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    delivery_assure_score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    # 标签全部申报制（§5.2：非平台推断）；取值域 = IndustryTemplate.industry_name /
    # ModuleCatalog.module_key
    industry_tags: Mapped[list[Any] | None] = mapped_column(JSON)
    module_tags: Mapped[list[Any] | None] = mapped_column(JSON)
    service_cities: Mapped[list[Any] | None] = mapped_column(JSON)
    home_city: Mapped[str | None] = mapped_column(String(32))
    # 围栏是「加权」不是「门槛」（§3.5：不排除围栏外候选）
    geo_fence_km: Mapped[int] = mapped_column(
        Integer, nullable=False, default=25, server_default=text("25")
    )
    # 同时接单上限 = floor(monthly_capacity_hours ÷ max(avg_delivery_hours, 1))
    # 自动计算，不允许手工设置（§4.2 A4 / BP 规则五）
    monthly_capacity_hours: Mapped[int | None] = mapped_column(Integer)
    avg_delivery_hours: Mapped[int | None] = mapped_column(Integer)
    # B3-1（FDU 对照分析 D-1 拍板）：产能/单均工时的核验证据链——与等级核验
    # 同规格（只存 source_uri 指针 + sha256 指纹，不存本体；核验人 = 平台
    # 管理员）。真实档案产能字段的唯一合法写入口 =
    # ``profiles.record_capacity_evidence``（此前仅仿真器写入；register
    # 路由负例明确拒收产能字段覆盖）。
    capacity_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    capacity_evidence_uri: Mapped[str | None] = mapped_column(String(500))
    capacity_evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    capacity_verified_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # 供给池生命周期（§3.5）：pending（注册不占名额）→ active（参与匹配）→ suspended
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    # M2 验收第 9 条：行来源（缺省 real＝真人自注册；仿真器造的档案显式写 simulated）
    data_origin: Mapped[str] = mapped_column(
        String(12), nullable=False, default="real", server_default="real"
    )


class FdeLevelEvidence(Base, TimestampMixin):
    """等级判定证据链（§3.3：等级不是自评，是基于已交付事实的核验）。

    每条 = 一次晋级的客观依据快照 + 核验人。依据单据只存 source_uri 指针 +
    sha256 指纹（红线：不存本体）。带教记录 = verified_by_user_id（§6.5）。
    """

    __tablename__ = "fde_level_evidence"
    __table_args__ = (
        CheckConstraint(
            "from_level IS NULL OR from_level IN ('L1', 'L2', 'L3', 'L4')",
            name="ck_fde_level_evidence_from",
        ),
        CheckConstraint(
            "to_level IN ('L1', 'L2', 'L3', 'L4')",
            name="ck_fde_level_evidence_to",
        ),
        Index("ix_fde_level_evidence_verified_by", "verified_by_user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    from_level: Mapped[str | None] = mapped_column(String(4))
    to_level: Mapped[str] = mapped_column(String(4), nullable=False)
    # 核验人（L1 平台运营 / L2 双签 / L3 双人 / L4 admin+技术合伙人——§3.3 表）
    verified_by_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    verified_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    # 核验时刻的客观计数快照（§3.3 判定数据来源：gates/quotes/settlements 查询结果）
    evidence_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # 依据单据指针 + sha256（红线：不存本体）
    source_uri: Mapped[str] = mapped_column(String(500), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)


class DispatchRuleVersion(Base, TimestampMixin):
    """权重与规则版本快照（§4.3/§6.2/规则表 B9）。

    权重唯一来源是版本表——Stage B 权重、等级映射分、席位份额全部进
    rule_snapshot JSON，不硬编码；改规则 = 新版本 + 公示（§6.2：重大调整
    提前 ≥30 天），旧 offer 的 match_breakdown.rule_version 永指当时版本。
    """

    __tablename__ = "dispatch_rule_versions"
    __table_args__ = (
        UniqueConstraint("version_no", name="uq_dispatch_rule_versions_version_no"),
        CheckConstraint("version_no >= 1", name="ck_dispatch_rule_versions_no"),
        CheckConstraint(
            "status IN ('draft', 'published', 'active', 'retired')",
            name="ck_dispatch_rule_versions_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="draft", server_default="draft"
    )
    # 快照内容：stage_b_weights / level_score_map / seat_shares /
    # top_n / tie_break 规则引用（§4.3/§6.2）；F 线 T2 起新层基线另含
    # five_seat 块（平台份额＋池内百份制）——冷启动档已废止（ADR-011 §3.9）
    rule_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # 生效日 ≥ 公示日 + 30 天（§6.2 重大调整公示；服务层发布/生效校验强制）
    effective_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    published_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class DeliverySettlement(Base, TimestampMixin):
    """席位级结算（§7.2：平台↔FDE 分账，与 Payment 客户↔平台收款绝不合并）。

    商务四席位 platform/region/city/delivery——与 delivery_packages 的执行
    四席位（lead/delivery/consult/qa）不同名不同义（§2.4 理由三）。
    状态机：draft → accrued → payable → paid，任一方争议 → disputed（§6.6）。
    """

    __tablename__ = "delivery_settlements"
    __table_args__ = (
        UniqueConstraint(
            "package_id", "settlement_key", name="uq_delivery_settlements_package_key"
        ),
        CheckConstraint(
            "status IN ('draft', 'accrued', 'payable', 'paid', 'disputed')",
            name="ck_delivery_settlements_status",
        ),
        Index("ix_delivery_settlements_delivery_user", "seat_delivery_user_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    package_id: Mapped[str] = mapped_column(
        ForeignKey("delivery_packages.id", ondelete="RESTRICT"), nullable=False
    )
    # 结算引用当时快照（§2.3 规则 2：争议仲裁看到的是「当时那一版」）
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    # 对齐 Payment.milestone_key 溯源（G3/G4/G8/SOW-C M1/M2/M3/D）
    settlement_key: Mapped[str] = mapped_column(String(20), nullable=False)
    # 计提基数 = 该里程碑实收金额（§7.3：基数=实收回款，不从分成池二次扣工时）
    base_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # 商务四席位（挂包不挂项目；金额份额 % 存 dispatch_rule_versions 快照）
    seat_platform_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    seat_region_agent_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    seat_city_partner_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    seat_delivery_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    platform_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    region_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    city_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    delivery_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # 当期累计预扣税额（§7.4 累计预扣法）
    withholding_tax: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=0, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(
        String(12), nullable=False, default="draft", server_default="draft"
    )
    # 冗余自 Payment.acceptance_passed_at（P0-4 新增列），accrued 起算时刻
    acceptance_passed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # 打款凭证指针（红线：不存本体）
    paid_proof_source_uri: Mapped[str | None] = mapped_column(String(500))
    paid_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class DispatchSettlementAllocation(Base, TimestampMixin):
    """五席位纵向分配明细（ADR-011 §5-A 选型 A，F 线 T1）。

    一结算 × 一席位一行；空缺席位**显式记 0 不省行**（ADR-011 §3.5 四条硬
    要求），原因码闭集与池内份数的唯一成文处 =
    ``docs/commercialization/rules/five-seat-split-rules.md`` 机器可读块
    （代码侧常量在 ``settlements.py``，T2 起 JSON↔常量↔迁移种子三方机器闸）。

    ``delivery_settlements`` 四总额列 = 本表**同一事务内派生的兼容镜像**
    （平台列 = 残差：平台份额＋拉单席位＋全部空缺吸收＋舍入尾差；region/
    city/delivery 三列分别镜像 province/county/delivery 席位），服务层
    ``allocate_five_seats`` 写入并断言 Σ明细 = Σ旧四列 = 基数；绕开本层的
    直写一律 409（``allocation_mirror_protected``）。
    """

    __tablename__ = "dispatch_settlement_allocations"
    __table_args__ = (
        UniqueConstraint(
            "settlement_id",
            "seat_key",
            name="uq_dispatch_settlement_allocations_settlement_seat",
        ),
        CheckConstraint(
            "seat_key IN ('platform', 'lead', 'delivery', 'county', 'province')",
            name="ck_dispatch_settlement_allocations_seat_key",
        ),
        CheckConstraint(
            "status IN ('paid', 'vacant')",
            name="ck_dispatch_settlement_allocations_status",
        ),
        # ② vacant ⇒ amount=0 且原因码必填（ADR-011 §3.5-1/§3.5-3）
        CheckConstraint(
            "status != 'vacant' OR (amount = 0 AND reason_code IS NOT NULL)",
            name="ck_dispatch_settlement_allocations_vacant_shape",
        ),
        # ③ paid ⇒ 无原因码（paid 行的金额即分成，无沉淀语义）
        CheckConstraint(
            "status != 'paid' OR reason_code IS NULL",
            name="ck_dispatch_settlement_allocations_paid_shape",
        ),
        # ④ payee 与 vacant 互斥；paid 行非平台席位必须有收款人（平台席位无 user）
        CheckConstraint(
            "status != 'vacant' OR payee_user_id IS NULL",
            name="ck_dispatch_settlement_allocations_vacant_payee_exclusive",
        ),
        CheckConstraint(
            "status != 'paid' OR payee_user_id IS NOT NULL OR seat_key = 'platform'",
            name="ck_dispatch_settlement_allocations_paid_payee_shape",
        ),
        # 平台席位无 users 收款人（payee 恒 NULL，与列注一致）
        CheckConstraint(
            "seat_key != 'platform' OR payee_user_id IS NULL",
            name="ck_dispatch_settlement_allocations_platform_payee_null",
        ),
        # 平台席位无池内份数（份额口径为 T×30%），其余席位必有
        CheckConstraint(
            "(seat_key = 'platform' AND shares_in_pool IS NULL)"
            " OR (seat_key != 'platform' AND shares_in_pool IS NOT NULL)",
            name="ck_dispatch_settlement_allocations_platform_shares_null",
        ),
        CheckConstraint(
            "shares_in_pool IS NULL OR shares_in_pool BETWEEN 0 AND 100",
            name="ck_dispatch_settlement_allocations_shares_range",
        ),
        CheckConstraint(
            "amount >= 0",
            name="ck_dispatch_settlement_allocations_amount_nonneg",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    settlement_id: Mapped[str] = mapped_column(
        ForeignKey("delivery_settlements.id", ondelete="RESTRICT"), nullable=False
    )
    seat_key: Mapped[str] = mapped_column(String(12), nullable=False)
    # 平台席位收款人 = 平台公司本身（非 users 行）⇒ 恒 NULL；其余席位 FK users
    payee_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # 池内份数（lead/delivery/county/province 各自的百份制份数；平台席位 NULL）
    shares_in_pool: Mapped[int | None] = mapped_column(Integer)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # paid = 有收款人的分成行；vacant = 空缺沉淀行（金额恒 0 + 原因码）
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    # 仅 vacant 必填（CHECK 联锁）；闭集见 settlements.ALLOCATION_REASON_CODES
    reason_code: Mapped[str | None] = mapped_column(String(40))
    # 分配依据的规则版本（比例唯一来源；T2 初始基线起必可溯，RESTRICT 防删）
    rule_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("dispatch_rule_versions.id", ondelete="RESTRICT")
    )


class Dispute(Base, TimestampMixin):
    """争议单（§6.6 四层仲裁 + §7.5 T+30 对账草稿，§8.1 第 8 张表）。

    L0 机器对账（每次必跑，对账单只存 source_uri 指针）→ L1 平台运营
    （≤¥50,000，48h 人工答复 SLA）→ L2 双人复核（双签留痕二期，goal-r6 留注⑯）
    → L3 外部（二期）。**处罚类动作 100% 人工**（BP §7.3.3 表 3）——本表
    只有「人工打开/人工裁决」写入路径，自动侧只产 L0 草稿。
    """

    __tablename__ = "disputes"
    __table_args__ = (
        CheckConstraint(
            "layer IN ('L0', 'L1', 'L2', 'L3')", name="ck_disputes_layer"
        ),
        CheckConstraint(
            "status IN ('draft', 'open', 'reviewing', 'resolved', 'closed')",
            name="ck_disputes_status",
        ),
        Index("ix_disputes_package", "package_id"),
        Index("ix_disputes_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    package_id: Mapped[str] = mapped_column(
        ForeignKey("delivery_packages.id", ondelete="RESTRICT"), nullable=False
    )
    # 对齐 Payment.milestone_key / DeliverySettlement.settlement_key 溯源
    settlement_key: Mapped[str | None] = mapped_column(String(20))
    layer: Mapped[str] = mapped_column(String(2), nullable=False, default="L0")
    status: Mapped[str] = mapped_column(
        String(10), nullable=False, default="draft", server_default="draft"
    )
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    resolution: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # L0 机器对账单指针（红线：只存指针 + 指纹，不存本体）
    l0_report_source_uri: Mapped[str | None] = mapped_column(String(500))
    # 争议锚定「当时那一版」快照（§2.3 规则 2）
    snapshot_hash: Mapped[str | None] = mapped_column(String(64))
    opened_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    handled_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # §6.6：L1 人工答复 SLA 48h（§6.2 唯一权威表 appeal_sla_hours）
    sla_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


# ════════════════════════════════════════════════════════════════════════════
# 交付者入池申请单（衔接方案 §11.12 决策 1A/2A，2026-12-11 拍板）
# ════════════════════════════════════════════════════════════════════════════
# 背景（A 席复核 2026-12-11）：`fde_engineer` 授予与席位激活是同一类结构病
# ——关键闸位只靠 admin 手工动作（users/service.py update_user /
# commercial activate_seat），无状态机、无审核留痕。本实体把「申请 → 审核 →
# provisional 预备入池 → 首单验收 → 正式席位」建模成一条可追溯流程：
#
# - 注册仍初始 viewer（registration INITIAL_ROLES 零变化）；
# - 审核通过 = admin 一次性显式授予 fde_engineer + delivery_eligibility=
#   eligible + 建 provisional 档案（status='active' 但排自动撮合）；
# - provisional 期间**只可人工指派**（matching 候选池排除），不可 claim、
#   不可正式结算分配（settlements 层校验）；
# - 首单交付验收后：同事务落 seat_fee 台账行 + 席位激活 + 档案转正；
# - 拒绝/撤回留痕，证据只存 source_uri + sha256（不存本体）。
#
# 与 ADR-002 的关系：commercial_role 不推导 users.role——角色授予发生在
# **审核动作**里（人工拍板一次性显式完成），不是数据推导。

DELIVERER_ADMISSION_STATUSES = (
    "submitted",     # 已提交，待审核
    "rejected",      # 审核拒绝（终态；可重新申请，新行）
    "withdrawn",     # 申请人自撤（终态）
    "provisional",   # 预备入池：可人工指派，不可自动撮合/正式结算
    "activated",     # 首单验收 → 席位激活 → 正式交付者（终态·好结局）
)


class DelivererAdmission(Base, TimestampMixin):
    """交付者入池申请单：申请 → 审核 → provisional → 首单验收 → 正式。

    一人同一时刻至多一张在途单（submitted/provisional 部分唯一索引兜底，
    服务层读-判-写窗口由 partial unique 兜底——与诊断认领同款纪律）。
    审核证据与验收证据都只存指针 + sha256（红线：证据不入库）。
    """

    __tablename__ = "deliverer_admissions"
    __table_args__ = (
        CheckConstraint(
            f"status IN {DELIVERER_ADMISSION_STATUSES!r}",
            name="ck_deliverer_admissions_status",
        ),
        # 申请材料：能力自证（过往交付案例等）只存指针 + 指纹
        CheckConstraint(
            "evidence_uri IS NULL OR evidence_sha256 IS NOT NULL",
            name="ck_deliverer_admissions_evidence_pair",
        ),
        # provisional/activated 必有审核时刻；reviewed_by 允许 SET NULL
        # （reviewer 账号注销/清理序不阻断历史行——裁决人留痕以 operation_
        # events 事件为权威，此处只钉「审过」的时刻事实）
        CheckConstraint(
            "status NOT IN ('provisional', 'activated') OR reviewed_at IS NOT NULL",
            name="ck_deliverer_admissions_review_shape",
        ),
        # provisional 必有审核意见；rejected 必有拒绝理由
        CheckConstraint(
            "status <> 'rejected' OR (decision_note IS NOT NULL AND decision_note <> '')",
            name="ck_deliverer_admissions_reject_note",
        ),
        # 首单验收落点：activated 必有验收项目与验收时刻
        CheckConstraint(
            "status <> 'activated' OR "
            "(first_delivery_project_id IS NOT NULL AND activated_at IS NOT NULL)",
            name="ck_deliverer_admissions_activation_shape",
        ),
        # 同一人同一时刻至多一张在途单（submitted/provisional）
        Index(
            "uq_deliverer_admissions_in_flight",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('submitted', 'provisional')"),
        ),
        Index("ix_deliverer_admissions_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="submitted", server_default="submitted"
    )
    # 申请人自述（≤500 字，与商机 note 同量级）
    statement: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # 能力自证材料：只存指针 + sha256（红线；原文在申请人手里）
    evidence_uri: Mapped[str | None] = mapped_column(String(500))
    evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    # 审核面（admin 拍板留痕）
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    reviewed_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    decision_note: Mapped[str | None] = mapped_column(Text)
    # 审核依据（书面材料指针 + 指纹；与申请材料分列——审核人可另行归档）
    review_evidence_uri: Mapped[str | None] = mapped_column(String(500))
    review_evidence_sha256: Mapped[str | None] = mapped_column(String(64))
    # 首单验收落点（activated 必填）
    first_delivery_project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL")
    )
    activated_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
