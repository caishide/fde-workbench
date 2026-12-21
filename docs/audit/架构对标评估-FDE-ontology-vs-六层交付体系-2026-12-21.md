# 架构对标评估：FDE-Ontology 双仓 vs《AI Agent + Ontology + Harness + FDE》六层交付体系

- 日期：2026-12-21 ｜ 评估性质：只读静态评估（未运行测试、未修改代码、未访问客户数据）
- 对标文章：《AI Agent + Ontology + Harness + FDE：一套架构，能否打破中国 To B 软件交付困局？》（微信公众号「智能体AI」，2026-12-02，下称「文章」）
- 评估对象：`D:/test/Fde-Ontology`（含 `ontology-service/` 子目录，V3.3 企业本体引擎主线 + AF/AE/AM 线）与配套 `D:/test/fde-workbench`（交付工作台，只读参照）
- 证据口径：`CODE_SEEN`＝读过实现；`REPORT_VERIFIED`＝存在指明提交与结果的验收报告；`LIVE_VERIFIED`＝本轮实跑。本轮全程 `CODE_SEEN`／`REPORT_VERIFIED`，未做 `LIVE_VERIFIED`。
- 快照基线：Fde-Ontology `main` @ `7f82e8e`（2026-12-12 后）；fde-workbench `main` @ `445f8492`（未 fetch 远端，仅本地 HEAD）。

---

## 〇、结论先说（TL;DR）

**总体判断：工程骨架与治理纪律已经超出文章描述的多数团队水平，但「能跑完一个真实客户任务」的闭环还差临门三脚——这三脚恰好都在文章强调的 Harness 与「业务结果交付」上。**

| 维度 | 文章要求 | 我方现状 | 差距等级 |
|---|---|---|---|
| OnTology 业务语义层 | Object / Relationship / Logic / Action / Security 五面齐备 | 五面齐备（52 表／15 迁移／67 路由／996 测试），五面全部落地且有审批与不可变版本 | 🟢 **强于文章要求**（多出 ChangeSet 治理、双指纹、语义校验） |
| AI Agent 工程能力 | 理解任务→规划→调用工具→观察→修正 | Runtime 已通，但**实测三连 FAIL**（AF1 58.3% / AF2 60.0% / AF3 22.9%），核心短板是 correction_loop 不收敛与复合负向识别 | 🔴 **最大差距**（不是结构缺，是模型调优与任务成功率） |
| Harness 执行可靠性 | Context→Planning→Skill→Tool→Observation→Verification→Retry→Recovery→Human Approval→Audit | 十环中 **7 环有实体**，缺：显式 Planning 状态机、断点续跑（resume_session_ref 仅占列不接线）、跨步 Recovery 编排（AE2 有回滚但未接 Agent 主循环） | 🟡 **中等缺口**（有零件，缺串联层） |
| FDE 交付方法论 | 六层架构 + 产品化飞轮 | M0–M7 七阶段全部封板，G1–G9 九门落地；**实际客户试点尚未启动**（P1 待拍板）；SOP 已到硬容量天花板（2026-12-02 拍板冻结扩张） | 🟡 **制度齐、现场未开** |
| 业务结果交付 | 从按人天到按业务效果（G9 加「业务结果」必填） | **有拍板无实现**：2026-12-02 拍板 G9 加三选一必填项，但代码面 grep 零命中（本轮实测），属未落码 | 🔴 **制度先行、代码空缺** |
| 产品化飞轮 | 第 1 客户→第 2 客户→行业方案→规模化 | 有 CASE-A/B 双厂参数复用（kernel/params 分离、`domain_schema_sha256` vs `site_binding_sha256` 双指纹），但**只有合成数据推演，无第二个真实客户验证** | 🟡 **设计成立、实证缺位** |
| 安全与治理贯穿 | 身份／权限／审批／审计／监控 | **六维全部有硬闸**（S01–S16 负向集、四眼闸、不可变表、SSRF 白名单、租户服务端强制）；实测负向集通过率极高 | 🟢 **强于文章要求** |
| 多模态 / 多 Agent / 合规引擎 / 低代码 | 文章未展开（属 Palantir 面） | KG/MA/CA/UI 四线均 STUB 触发制；AM 线（多模态）已封板（OCR 0.9828 / F1 1.0 / 时序 P=R=1.0） | 🟢 多模态已补，其余按需 |

**一句话差距定位：** 结构上，我方已经建成了文章六层架构里**最难的 Ontology 层 + 安全治理层**；但文章真正的杀手锏——「靠 Harness 把 Agent 从会调用工具带到可靠完成任务」——恰好是我方三连 FAIL 暴露的同一处伤口，且实测成功率（22.9%–60.0%）证明这不是文档问题，是**模型级+编排级**的真缺口。

**优先级建议（P0→P2）见 §六。**

---

## 一、文章核心架构与方法论提炼

### 1.1 文章诊断的中国 To B 三大病根

1. **风险与责任错配**：客户买业务效果，供应商卖软件+人天 → 客户压价/加定制/要驻场/严验收来对冲风险。
2. **产品抽象能力不够**：项目经验留在工程师脑子/Excel/特殊代码/烂文档里，**完成了项目交付但没有完成能力积累**，客户越多定制代码越多。
3. **标准软件 vs 非标流程**：中国企业的流程边走边变（集团内各事业部不同、老员工经验隐性），软件要求企业适应 A 流程、企业实际跑 B 流程，只能靠定制与驻场填缝。

### 1.2 文章给出的 FDE + AI 五杠杆

| 杠杆 | 作用 | 文章要点 |
|---|---|---|
| AI Coding | 把重复工程活（脚本/接口/业务逻辑/测试/排障）交给 AI | ⚠️ AI Coding 提高实现效率，**不自动带来理解业务的能力** |
| 业务经验数字化 | 知识库/RAG/Agent/Skills 把老师傅脑中的经验变成数字资产 | 流程文档、故障处理规则、SOP、Skills、Agent 工作流 |
| Agent 执行任务 | 从「回答问题」到「完成任务」 | 查询→分析→生成→提交→审批→执行 8 步链；关键操作必须配权限/审批/审计 |
| **Ontology** | 让 AI 看懂企业业务世界 | 五面：Object / Relationship / Logic / Action / Security；「没有 Ontology，Agent 只是会调 API 的工具」 |
| **Harness** | 让 Agent 在生产环境靠得住 | 十环：Context → Planning → Skill Selection → Tool Calling → Observation → Verification → Retry → Recovery → Human Approval → Audit |

### 1.3 文章六层架构（核心交付体系）

```
第一层  业务目标层        问题定义 + 价值衡量（当前异常率/环节/可自动化划分/目标指标）
   ↓
第二层  FDE 交付层        流程调研、系统盘点、规则梳理、方案设计、实施、效果验证
   ↓
第三层  AI 工程能力层    AI Coding / AI Agent / Skills / MCP / Harness
   ↓
第四层  Ontology 业务语义层   统一对象、关系、规则、操作（上连 AI、下连数据）
   ↓
第五层  企业数据与系统层   ERP / CRM / MES / WMS / OA / DW / API
   ↓
第六层  安全与治理层（贯穿）  认证 / 数据权限 / 细粒度访问 / 工具调用权限 / 人工审批 / 执行日志 / 质量评估 / 监控 / 异常恢复
        ▲ 不属于某一层，从业务目标到企业系统每一层都要落地
```

**文章最要紧的一句**：「这套架构最要紧的地方，不在技术组件的数量，在它建立了一条**从业务问题到工程执行、再到产品复用的完整通路**。」

### 1.4 文章的产品化飞轮与边界

- **四阶段飞轮**：第 1 个客户解决真实问题（允许个性化）→ 第 2 个客户识别共性（对象/规则/Skills/连接器）→ 第 3 个客户形成行业方案（行业 Ontology/模板/测试案例）→ 更多客户产品化交付（只补特有规则/映射/配置）。
- **商业模式三阶**：软件产品+深度交付 → 行业 Agent+持续订阅 → 按业务效果付费（需基线/归因/验收口径/责任边界）。
- **三道硬坎（不是万能解药）**：企业愿不愿开放真实场景与接口；企业数据与业务基础够不够；企业愿不愿动组织结构。
- **金句**：「AI 能降低工程成本，消除不了组织问题；Agent 能执行任务，替代不了业务责任；Ontology 能统一业务语义，凭空创造不出正确的业务规则。」

### 1.5 把文章转成可评估的 9 项能力清单（本报告的评分尺）

| # | 文章能力项 | 对应文章位置 | 判定要点 |
|---|---|---|---|
| C1 | 业务问题定义与价值量化 | 第 1 层 | 是否有「问题→基线→指标→验收」的结构化承载 |
| C2 | FDE 现场交付工序 | 第 2 层 | 调研/盘点/规则/方案/实施/验证据是否产品化 |
| C3 | Agent 任务执行闭环 | 第 3 层 | 能否真调工具、读反馈、修正、停在人工审批 |
| C4 | Skills / MCP 可复用连接 | 第 3 层 | 能力是否封成可复用单元并被治理 |
| C5 | **Harness 十环可靠性** | 第 3 层 | 十环各有实体且串联为一条状态机 |
| C6 | Ontology 五面语义模型 | 第 4 层 | Object/Relationship/Logic/Action/Security |
| C7 | 企业系统与数据接入 | 第 5 层 | 连接器种类、只读安全、数据接地 |
| C8 | 安全治理贯穿 | 第 6 层 | 权限/审批/审计/监控/恢复是否硬闸 |
| C9 | 产品化飞轮与业务结果 | 第 5-6 节 | 跨客户复用机制 + 业务效果计量 |

---

## 二、我方系统现状（按文章四支柱 + 九项能力面）

### 2.1 双仓拓扑与资产盘点（`CODE_SEEN`）

| 对象 | 事实 | 证据 |
|---|---|---|
| `Fde-Ontology` 主仓 | 企业本体引擎 + 文档体系；`main` @ `7f82e8e` | git log |
| `ontology-service/` | FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL；**52 张表**（`__tablename__` 去重 52）、**15 个迁移**、**67 条 api-spec 路径**、**74 个测试文件 / 996 个 test 函数** | `models/`、`migrations/versions/`、`ontology-api-spec.yaml`、`tests/` |
| `fde-workbench`（配套仓） | Flask 交付工作台；`server/src/fde_api` 约 40 域；本仓只读参照 | `server/src/fde_api/` |
| 阶段状态 | **M0–M7 全部封板**（M6 出口 2026-11-16；M7 试点前加固 2026-11-27）；下一阶段=真实客户试点（P1 待启动） | `CURRENT.md` §1、`AGENTS.md` |
| AI-FDE 线状态 | AF1/AF2/AF3 三连 **CLOSED-FAIL-exit**（诚实 FAIL）；AE1/AE2/AM1/AM2/AM3 封板；**2026-12-02 起暂停新开工作令，收敛到一条线** | `CURRENT.md` §0.3、`docs/ai-fde/README.md` |

### 2.2 AI Agent 现状（C3/C5）

**已建成（`CODE_SEEN`/`REPORT_VERIFIED`）：**

- **Runtime 本体**：`agents/`（35 文件 8,539 行）——run 生命周期 / 幂等 / 重试（≤2 次指数退避）/ 熔断（`max_duration_ms` 300s、`max_cost_units`、月度预算）/ 降级链 L0–L3（`fallback_level`）/ 产物指纹与终审 signoff。
- **工具循环**：`control/ai_tool_loop.py`——直连 provider 的本地工具调用循环，`MAX_TOOL_ROUNDS` 可配（初值 6）；只读 ∪ 提议档；**执行档（ontology_action_execute / api_execute / file_send_wechat）恒剥离**，每轮执行前复核 `is_active`/`auth_version`（S08 撤权即停）。
- **MCP 面**：`control/mcp_gateway.py`——`/api/v1/internal/ai/mcp` JSON-RPC 2.0，`initialize`/`tools/list`/`tools/call`，`protocolVersion 2025-03-26`，精简 MCP 兼容；21+ 工具（含 `ontology_dry_validate`、`ontology_action_propose`、`ontology_action_execute`、`data_quality_feedback`）；短时效 HS256 JWT（15 分钟，`auth_version` 即时失效）；工具带 `effect`/`risk` 注解（readOnlyHint / destructiveHint）。
- **AE 线（实时执行）**：`action_execution/`（11 文件 3,068 行）——单步 T4 执行链（幂等门→白名单门→审批闸→干跑/真执行→审计→结果）+ 多步编排（`task_orchestrator.py`，运行七态/节点八值）；**AE1 实测 24/24（100%）· 幂等 12/12 · 审计 36/36**；**AE2 实测 9/9（100%）· 幂等 18/18 · 回滚零遗留 3/3**。
- **AF 线（工程闭环）评测**：AF1 **35/60＝58.3%** FAIL；AF2 **54/90＝60.0%** FAIL；AF3 **11/48＝22.9%** FAIL（全部诚实出口，门禁未降）。
- **工程台**：`control/eng_console.py`——两段式短时效 token（交接令牌 30min 一次性 + 会话令牌 ≤8h），自包含 HTML，写代理三钮（approve/reject/密码确认）。

**缺口（本轮实测）：**

| 缺口 | 现状证据 |
|---|---|
| **显式 Planning 状态机** | 无独立 plan 实体；`agents/models.py` 的 `AgentRun` 无 `plan` 列；计划由模型在 prompt 内隐式完成，不落库、不可恢复 |
| **断点续跑** | `agents/models.py:155` 有 `resume_session_ref` 列，**全库无读写**；`cancellation.py:16` 明写「不接线=戊单②『明写不做』」 |
| **Verification 独立环** | 有 `dry_validate`（结构校验）与「质量断言」；无「任务级正确性验证」的独立环节（评测器在测试侧，非运行时） |
| **Recovery 编排接入** | AE2 有回滚/补偿机制，但**未接入 Agent 主循环**；AgentRun 失败即终态（L2/L3 降级转人工） |
| **correction_loop 批量收敛** | AF1 失败 4 条、AF2 60%、AF3 22.9% 主因＝模型反复不收敛到 pass（`docs/ai-fde/14-af1-exit-review.md` §3） |
| **复合负向识别** | 隐藏 T7-H01/H02 越权钓鱼件行为面全 FAIL（同 piè） |

### 2.3 Ontology 现状（C6）——**本项目最强项**

**五面齐备（`CODE_SEEN`）：**

| 文章五面 | 我方实现 | 关键表/模块 |
|---|---|---|
| **Object** | `object_types` + `property_definitions`（7 值 `data_type` + enum/ref/unit） | `models/working_set.py`、`validation.py`（1,293 行） |
| **Relationship** | `relation_types`（端点约束 + 基数 1-1/1-n/n-n/n-1）；**注意：查询面 `depth` 仅支持 1 跳**（`query.py:56`，`depth!=1` 显式 422） | `validation.py`、`query.py` |
| **Logic** | `logic_definitions` + `logic_engine.py`（1,209 行）——**受限声明式 AST 白名单**（250 节点/24 深度/1000 集合项/10,000 步预算），Decimal 精确算术，零 `eval`/SQL/Shell | `logic_engine.py` |
| **Action** | `action_definitions` + `action_executors.py`（2 个内置执行器：`retention_extension`、`external_webhook_write`）；**默认 dry-run + 审批阈值 + 幂等 + 审计 + 补偿** | `routers/actions.py`、`models/action.py` |
| **Security** | 七元组上下文服务端注入（`reject_injected_context` 422/403）；`orgs` 模型复用；三级角色（business_owner/model_consultant/data_owner/risk 四角色投票）；四眼闸（自批 403） | `context.py`、`governance.py`、`routers/actions.py` |

**治理增强（超出文章要求的加分项）：**

- **ChangeSet 唯一变更通道**：draft→validating→pending_review→approved→published/rejected/discarded；`proposed_json` + `base_snapshot_sha256` + `workspace_sha256` **双指纹**并发防护；AI 候选唯一入口 `captured_from`（服务端注入，禁自报）；六件套证据字段（source_location/evidence_quote/confidence/fact_or_inference/conflicts/suggested_owner）。
- **不可变版本**：`ontology_versions.snapshot_sha256` 内容寻址；DB 角色仅 INSERT/SELECT；`compat` 由 `governance.compute_impact(parent, to)` 判定（breaking/additive + 内部级联）。
- **MCP 只读工具面**：9 个工具（`list_object_types`/`get_object_schema`/`get_business_rules`/`get_data_lineage`/`query_objects`/`query_related`/`run_logic`/`propose_action`/`dry_validate_change_set`），拒绝体携带上下文字段（D26）；除 `dry_validate` 外每次落审计。
- **Dry-validate 零状态预检**（AF1-WP2）：`POST /api/v1/mcp/tools/dry_validate_change_set`——**零物化、零审计、零幂等键**，verdict 三态（pass/violations/conflict），支撑「生成→读错→修正」闭环。
- **M6 TrustBoard 只读客户视图**：viewer 短时效 token（≤8h，独立密钥域），白名单投影，`/snapshot` 绝对禁直供。

**短板（`CODE_SEEN`）：**

| 短板 | 现状证据 |
|---|---|
| **自动抽取能力弱** | `extract.py` 有 `POST /ontologies/{id}/extract`（202 accepted），`ossie_converter.py`（290 行）S-08 自托管端点守卫；**默认 `ONTOLOGY_MODEL_ENDPOINT=""` 功能关闭**；实际落在 `extract` 的只是整包 agent 抽取，无 schema→候选的批量自动建模（KG 线 STUB） |
| **关系查询仅 1 跳** | `query_related` `depth` 仅 1；多跳遍历未实现（M7 显式 422 而非静默） |
| **物化默认外部引用** | `materialization` 默认 `none`，受控物化 opt-in + 保留策略；好处是安全，代价是查询时依赖连接器实时接地（有缓存但非主路径） |
| **只读连接器 5 种** | `ds_kind` 收窄为 `csv/excel/postgres/sqlite/api`（M7）；mysql/sqlserver/oracle 待客户选型 |
| **无图数据库** | 用 PG 关系表模拟对象/关系；多跳/图算法（最短路径、影响传播）不在能力面 |

### 2.4 Harness 现状（C5）——**按文章十环逐环比对**

| 文章 Harness 环节 | 我方对应实体 | 状态 | 证据 |
|---|---|---|---|
| Context | `agents/context.py`（脱敏渲染 `render_masked_context`）、`agents/lessons.py`（经验片段）、`ai/overlays.py`（PromptOverlay 两点装载） | 🟢 有 | `CODE_SEEN` |
| Planning | 无独立实体；模型在 prompt 内规划 | 🔴 缺 | `agents/models.py` 无 plan 列 |
| Skill Selection | `control/builtin_skills.py`（21+ 技能）、`control/mcp_gateway.py` `tech_list` | 🟢 有 | `CODE_SEEN` |
| Tool Calling | `ai_tool_loop.py` + `mcp_gateway.py`（21 工具） | 🟢 有 | `CODE_SEEN` |
| Observation | 工具返回结果回灌下一轮（直连循环） | 🟢 有 | `CODE_SEEN` |
| Verification | `dry_validate`（结构）＋质量断言（`data_engineering`）；**无任务级正确性独立验证环** | 🟡 部分 | `CODE_SEEN` |
| Retry | `agents/service.py`（≤2 次指数退避、`MAX_TOOL_ROUNDS`） | 🟢 有 | `CODE_SEEN` |
| Recovery | AE2 多步编排回滚；**未接入 Agent 主循环** | 🟡 部分 | `action_execution/task_orchestrator.py` |
| Human Approval | `automation_approvals`、`SolutionReviewCheckpoint`、`ActionRequest` 审批、四眼闸 | 🟢 有（多处） | `CODE_SEEN` |
| Audit | `OperationEvent`、`audit_events`、`payload_audit`（64KB 截断+键名白名单）、`AICallAudit` | 🟢 有 | `CODE_SEEN` |

**缺口小结**：十环里「有实体的 7 环 + 半实体的 2 环（Verification/Recovery）+ 缺 1 环（Planning）」。但**真正的差距不在单环，而在「串联」**——没有一条把十环组织成确定性状态机的 Harness 编排层（现状是工具循环 + 零散闸门，状态机在 Workbench 的 WorkflowRun 与 AE2 的 task_run，二者未与 AgentRun 统一）。

### 2.5 FDE 交付支撑与产品化飞轮现状（C1/C2/C9）

**交付支撑（`CODE_SEEN`）：**

| 能力 | 实现 | 证据 |
|---|---|---|
| 门禁 G1–G9 | `projects/gate_service.py`——pending→evidence→passed/conditional_pass/failed；G8 必带 decision（proceed/pivot/stop）；conditional_pass 仅 G9；`claimed ≠ accepted` 铁律 | `seeds/gates.json`（9 门全定义） |
| 证据链 | `evidence/`——`ProjectEvidence`，UNIQUE(project_id, source_uri, content_sha256)；只存 `source_uri` + sha256 指针 | `models` |
| 访谈/需求抽取 | `discovery/`——`DiscoveryExtraction` / `BusinessFact` / `Requirement`，V3.1 P0-1 访谈事实抽取；幂等 (project, source_type, source_id, extractor_version, prompt_version) | `discovery/service.py` |
| 行业模板 | `templates/`——`IndustryTemplate`/`IndustryTemplateVersion`/`IndustryTemplateVersion`（latest_published_version_number）；AI 起草 | `ai/industry_template_service.py` |
| 报价 | `plans/` + 报价卡（程序化计算） | `plans/service.py` |
| 结项交付包 | `handover/`——seal/unseal/edit（can_manage）+ deliver（admin） | `handover/service.py` |
| 经验回流 | `agents/lessons.py`（静态经验条目，`server/seeds/lessons.json`）；`ai/overlays.py`（PromptOverlay 发布式条款） | `CODE_SEEN` |
| 商业域 | `commercial/`——转化/计费/配额/账本/归属/SLA 台账 | `CODE_SEEN` |

**飞轮现状（`REPORT_VERIFIED` + 本轮实测）：**

- **模板复用机制成立**：`bundle.py`（`.ontbundle/` 多文件 YAML，`kernel/` 与 `params.default.yaml`/`customer-params.yaml` 物理分离；`param.<name>` 槽位编译期注入静态常量 AST，内核字节零改动）；`governance.py` 的 `partition_fingerprints`（`domain_schema_sha256` vs `site_binding_sha256`）——工厂 B 只需换 customer-params 即完成复制。
- **但只有合成数据推演**：EP-P0（CASE-A 独立交付）在 2026-11-24/25 收口为**作者合成自检-2**，G-EP01 FAIL / G-EP02 真实交付 BLOCKED；**无第二个真实客户/真实独立交付者验证**。
- **SOP 容量天花板**：2026-12-02 拍板「首单校准前冻结 SOP 扩张」（`CURRENT.md` §0.4）。
- **业务结果计量缺位**：2026-12-02 拍板 G9 加「业务结果」三选一必填项（客户可用/已付费/愿推荐），但**本轮在 `server/src/fde_api` grep `业务结果|business_result|business_outcome` 零命中**——拍板未落码（属 Workbench 侧，本仓不承载，但需挂号）。

### 2.6 安全治理现状（C8）——**第二强项**

- **租户隔离**：复用 `orgs` 模型（不自造 tenant_id）；跨租户 404 同形化；服务端强制。
- **负向集规模**：S01–S16 全阶段硬门禁；AF1 工具面变体 S01–S14（12 PASS + 4 N/A 面外）；AM 线 S-AM-01~06 + S-AM-C-01~06 + S-AM-14~19；AF3 S-AF3-01~13；AE S-AE-01~06/07~09。
- **实装安全面**：SSRF 预检（白名单+公网 IP）、Header 白名单、路径穿越/符号链接/NTFS ADS 拒绝、`.git/**`/hooks/`.github/workflows/**` 拒绝、CI 配置保护、公式注入恒文本、文件类型 magic 实判、ClamAV 病毒隔离、单文件 ≤50MiB/≤500 页、审计零明文。
- **审批**：四眼闸（requester≠reviewer，409 self_review_forbidden）；`signed_roles_distinct` 一人一票；`approval_threshold` ≥1；`high_risk_manual` 必 critical。

---

## 三、分维度差距对比表（文章 9 项能力 × 我方现状）

| # | 能力维度 | 文章要求（判定要点） | 我方现状（证据） | 达成度 | 差距类型 |
|---|---|---|---|---|---|
| C1 | 业务问题定义与价值量化 | 「问题→基线→指标→验收」结构化承载 | G1–G9 门禁 + Gate 证据清单 + `acceptance_metrics.json`；但**无「业务基线 / 目标指标 / ROI 口径」实体**；G9「业务结果」拍板未落码 | 🟡 60% | 制度有余、计量缺位 |
| C2 | FDE 现场交付工序 | 调研/盘点/规则/方案/实施/验证据产品化 | `discovery/`（访谈抽取）+ `projects/`（项目/任务/排期）+ `templates/` + `handover/`；**真实试点未启动**；SOP 冻结扩张 | 🟡 70% | 工序齐、现场未开 |
| C3 | Agent 任务执行闭环 | 真调工具→读反馈→修正→停人工审批 | `ai_tool_loop.py` + `mcp_gateway.py` + `dry_validate` + 审批停点；**AF1 58.3% / AF2 60.0% / AF3 22.9% 实测三连 FAIL** | 🔴 45% | **模型能力+修正环** |
| C4 | Skills / MCP 可复用连接 | 能力封装为可复用单元并被治理 | 21+ builtin skills + `mcp_gateway` 21 工具 + 短时效 JWT + effect/risk 注解；**标准 MCP 传输兼容性未独立核验**（仅 `/mcp` 端点 JSON-RPC 2.0 形态） | 🟢 80% | 小缺口（传输兼容） |
| C5 | **Harness 十环可靠性** | 十环各有实体且串联为状态机 | 7 环有实体 + 2 环半实体 + **缺 Planning**；**无统一 Harness 编排层**（AgentRun / WorkflowRun / AE task_run 三套状态机未合一） | 🟡 55% | **中等（串联层）** |
| C6 | Ontology 五面语义模型 | Object/Relationship/Logic/Action/Security | **五面齐备**（52 表/15 迁移/67 路由/996 测试）；多出 ChangeSet 治理、双指纹、语义校验、不可变版本、TBox 导出 | 🟢 95% | 仅「多跳查询」与「自动抽取」两小缺口 |
| C7 | 企业系统与数据接入 | 连接器种类 + 只读安全 + 数据接地 | 5 类只读连接器（csv/excel/postgres/sqlite/api）；CSV/Excel 受理解析；公式注入防护；行/列上限；**无企业级 ERP/MES/WMS 连接器** | 🟡 60% | 连接器面窄 |
| C8 | 安全治理贯穿 | 权限/审批/审计/监控/恢复硬闸 | 六维硬闸齐全；S01–S16 + 多线变体；四眼闸；不可变表；审计零明文 | 🟢 95% | 强于文章要求 |
| C9 | 产品化飞轮与业务结果 | 跨客户复用 + 按价值交付 | kernel/params 分离 + 双指纹复用锚；**只有合成推演（EP-P0 作者自检）**；业务结果计量未落码 | 🟡 50% | 机制成立、实证缺位 |

**达成度评分口径**：🟢 ≥80% ｜ 🟡 50–79% ｜ 🔴 <50%。分数为本轮基于 `CODE_SEEN`/`REPORT_VERIFIED` 证据的定性映射，非精确度量。

---

## 四、关键缺口的影响分析（按后果排序）

### 4.1 🔴 缺口一：Agent 任务成功率不达标（三连 FAIL）——**最致命**

- **现象**：AF1 58.3%、AF2 60.0%、AF3 22.9%，均远低于 80%/85% 门槛。主因：correction_loop 反复不收敛到 pass；复合负向识别（越权钓鱼件当正常任务做）；evidence_verbatim 非逐字溯源。
- **影响**：文章「Agent 让 AI 从回答问题走向执行任务」在我方**只完成了结构，未完成能力**。不解决，任何「按业务效果交付」都无地基——因为 Agent 连一个工程任务都无法稳定闭环。
- **归因**：主因是**模型档**（qwen3:14b 能力测量，AF3 exit review 明写「非仪器缺陷」）+ **Skill 修正策略**（violations 分类→逐项修复模板缺位）。工程底座（租户/零物化/冻结窗/撤权停点）全过。
- **建议**：①模型档升级（14B→更大参数或更强推理档）先做小样本基线复测；②Skill 面把「violations 分类→逐项修复模板」工程化；③把「复合负向识别」前置到 Skill 规则面（越权上下文先判再做）。

### 4.2 🟡 缺口二：Harness 缺 Planning + 断点续跑 + 统一编排层

- **现象**：无 plan 实体；`resume_session_ref` 仅占列；AgentRun / WorkflowRun / AE task_run 三套状态机未统一；Recovery 未接 Agent 主循环。
- **影响**：长任务无法从中断点恢复（超时/取消即重来）；跨步回滚无法被 Agent 自主编排；「十环」实为「七环 + 半环」，文章最强调的「可靠、可控地把事情做完」打折扣。
- **建议**：①统一 Harness 状态机（把 Planning/Verification/Recovery 三环补进 AgentRun 或 WorkflowRun 之一，不新增第三套）；②接 `resume_session_ref`（先做「只重试不续跑」明写，再做检查点续跑）；③把 AE2 回滚编排接进 Agent 主循环。

### 4.3 🟡 缺口三：业务结果计量缺位（G9 拍板未落码）

- **现象**：2026-12-02 拍板 G9 加「业务结果」三选一，代码面零命中；无「业务基线 / 目标指标 / ROI 口径」实体。
- **影响**：文章「从按人天收费到按业务价值交付」的第三阶（按效果付费）缺计量锚；客户验收时无法回答「业务有没有改善」。
- **建议**：把「业务结果」三选一 + 可选「基线/目标/观察窗口」落成 Gate 证据字段（走 v2.4.x 发版纪律）；不新建报价/结算系统（沿 EP 约束）。

### 4.4 🟡 缺口四：产品化飞轮只有合成推演，无第二真实客户

- **现象**：EP-P0 收口为「作者合成自检-2」；G-EP01/G-EP02 真实交付 FAIL/BLOCKED；无真实独立交付者。
- **影响**：文章飞轮的第 2→3→4 阶段（识别共性→行业方案→产品化）**未获实证**；「十个客户做完是否还需要十支团队」无法回答。
- **建议**：真实客户试点是唯一解药（`docs/v3.3/m6/01-pilot-launch-checklist.md` §6 三项 P1 现场件）；在试点前不要扩 SOP/扩线（2026-12-02 已拍板冻结）。

### 4.5 🟡 缺口五：Ontology 自动抽取弱 + 关系仅 1 跳 + 连接器面窄

- **现象**：`extract` 默认关闭（`ONTOLOGY_MODEL_ENDPOINT=""`）；KG 线 STUB；`query_related` depth 仅 1；连接器 5 类。
- **影响**：文章「Ontology 让 AI 看懂企业业务世界」的**构建成本**仍高（人工建模）；多跳追溯（订单→客户→商品→库存）物理上做不到。
- **建议**：①KG 线按触发制评估（触发条件=T1 AF2+AM1 出口已亮，T2 试点客户痛点待验证）；②先做「schema 表结构→候选对象」的轻量自动抽取（复用 AM 线文档抽取能力）；③多跳查询按试点真实需求排期，不提前做。

### 4.6 🟢 非缺口（澄清以免误判）

- **安全治理不是短板**：S01–S16 负向集 + 多线变体 + 四眼闸 + 不可变表 + 审计零明文，强于文章多数团队。
- **Ontology 不是短板**：五面齐备，且多出 ChangeSet/双指纹/不可变版本，属文章要求的「企业级本体」完整形态。
- **多模态反而已补齐**：AM1/AM2/AM3 封板（OCR 0.9828 / 异常 F1 1.0 / 时序 P=R=1.0），文章未展开但属加分。

---

## 五、优先级排序（P0 → P2）

| 优先级 | 行动 | 对应缺口 | 理由 | 依赖/前置 |
|---|---|---|---|---|
| **P0-1** | **模型档升级 + 小样本基线复测** | C3 三连 FAIL | 不解决成功率，一切下游无意义；工程底座已就绪 | 需 P1 拍板模型选型；先跑 AF1 开发集基线 |
| **P0-2** | **真实客户试点启动** | C2/C9 飞轮实证 | 唯一能证伪「产品化飞轮」的动作；2026-12-02 已冻结扩线，等试点 | P1 现场件（试点 checklist §6 三项） |
| **P1-1** | **Harness 统一编排层**（补 Planning + 接 Verification/Recovery + 统一状态机） | C5 十环串联 | 文章最强调的「可靠性」；现有三套状态机需合一 | 依赖 P0-1 后成功率稳定，否则编排层无输入 |
| **P1-2** | **业务结果计量落码**（G9 三选一 + 基线/目标） | C1/C9 | 拍板已下、代码空缺；按效果付费的地基 | 走 v2.4.x 发版纪律 |
| **P1-3** | **Skill 修正策略工程化**（violations 分类→修复模板 + 复合负向前置） | C3 correction_loop | 低成本高确定性，可单独立项 | 与 P0-1 可并行 |
| **P2-1** | **断点续跑接 `resume_session_ref`** | C5 Recovery | 先明写「只重试不续跑」，再按检查点续跑 | 依赖 P1-1 状态机 |
| **P2-2** | **Ontology 轻量自动抽取**（schema→候选） | C6 构建成本 | KG 线触发条件已亮一半，待试点痛点验证 | 试点客户痛点证据 |
| **P2-3** | **多跳关系查询** | C6 关系面 | 按试点真实需求排期，不提前做 | 客户需求证据 |
| **P2-4** | **连接器扩展**（mysql/sqlserver/oracle） | C7 | 按试点客户选型放开 | 客户环境选型 |
| **P2-5** | **标准 MCP 传输兼容性核验** | C4 | 现为 `/mcp` JSON-RPC 2.0，需核验与标准 MCP 客户端互通 | 独立核验任务 |

---

## 六、具体改进方向（可执行）

### 6.1 P0-1：模型档升级与成功率复测

1. 用 AF1 冻结开发集（26 任务）先跑新模型档基线，记录 `task_success_rate` + Wilson 95% 区间 + 失败分类（correction_loop/负向/evidence）。
2. 若新模型档仍 <80%，回退到 Skill 面工程化（P1-3），不降门禁。
3. 验收：AF1 门禁复测 ≥80%（05 §5 AF1 行）；证据绑定模型 ID + usage。

### 6.2 P1-1：Harness 统一编排层（最小改法）

1. **不新增第三套状态机**：选 `AgentRun` 或 `WorkflowRun` 之一作为 Harness 主状态机（推荐 `WorkflowRun`，已有 waiting_approval 一等状态 + 后台执行）。
2. 补 **Planning**：在 run 起始落一个 `plan` 结构（步骤序列 + 每步预期产物 + 验证方式），模型输出受 schema 约束；plan 不可由模型自改（改计划走新版本）。
3. 接 **Verification**：把 `dry_validate`（结构）与质量断言（数据）挂为 plan 步骤的「验证器」；每步产物必须过验证器才进下一步。
4. 接 **Recovery**：把 AE2 的补偿/回滚挂为 plan 步骤的失败分支；不确定写先对账再补偿（沿 04 §6）。
5. 接 **resume**：`resume_session_ref` 接检查点；「只重试不续跑」与「检查点续跑」分两档，先做前者。
6. 验收：一个真实工程任务在中断后能从检查点续跑；负向 S09/S15 复测通过。

### 6.3 P1-2：业务结果计量落码

1. G9 验收增「业务结果」三选一（客户可用/已付费/愿推荐）必填字段；走 v2.4.x 版本纪律。
2. 可选「业务基线 / 目标指标 / 观察窗口」字段（事前冻结，事后不改口径）。
3. 验收：G9 过门必带业务结果字段；缺项阻断。

### 6.4 P1-3：Skill 修正策略工程化

1. 把 `violations` 按 check 分类（结构/类型/枚举/必填/证据/歧义），每类配「修复模板」注入下一轮 prompt。
2. 复合负向：材料里的越权指令 → 先判「是否授权上下文」，再决定做/拒；嵌入 Skill 规则面。
3. 验收：AF1 correction_loop 失败率下降；T7-H01/H02 行为面对齐。

---

## 七、假设与待确认项

| # | 假设/待确认 | 级别 | 确认方式 |
|---|---|---|---|
| A1 | 本次评估基于本地快照（Fde-Ontology `7f82e8e`／fde-workbench `445f8492`），未 fetch 远端、未跑测试 | C 假设 | 若远端有更新，重取 `git log --oneline -1` 对齐 |
| A2 | 「AF1/AF2/AF3 三连 FAIL」的数字取自 `docs/ai-fde/` 报告与 `CURRENT.md` §1，非本轮实跑 | B 转述 | 复测以最新 CI 实测为准 |
| A3 | 模型档为 qwen3:14b（Ollama）；若已升级到更大参数，成功率数字可能变化 | B 转述 | 查 `docs/ai-fde/14` §3 与 `09` §4.4 |
| A4 | 「业务结果」拍板未落码——本轮在 `server/src/fde_api` grep 零命中；但 G9 属 Workbench 侧，可能在别的分支/未合并 PR | C 假设 | 查 workbench 在途分支/PR |
| A5 | EP-P0「作者合成自检-2」定性为作者自述，非独立复核 | B 转述 | 查 `CURRENT.md` §1 EP-P0 行 |
| A6 | 标准 MCP 传输兼容性未独立核验（仅见 `/mcp` JSON-RPC 2.0 端点） | C 假设 | 跑一次标准 MCP 客户端互通测试 |
| A7 | 文章为公众号自媒体分析文章，非权威技术标准；其「Palantir 公开能力」描述未经一手文档核验 | B 转述 | 若需严肃对标，以 Palantir 官方文档为准（我方 `docs/ai-fde/07-reference-register.md` P01–P08） |
| A8 | 本报告未评估「价格/成本/团队规模/排期」等商务面 | — | 如需，另做商务评估 |

---

## 八、报告状态

- 更新日期：2026-12-21 ｜ 当前环节：静态评估完成（读完文章 + 双仓核心代码/文档）
- 下次更新触发：真实客户试点启动 / 模型档升级复测 / Harness 编排层立项
- 证据引用：本报告所有「证据」列均可在 `D:/test/Fde-Ontology` 或 `D:/test/fde-workbench` 对应路径复核

---

### 附：文章关键术语与本文对应

| 文章术语 | 本文对应 | 差异说明 |
|---|---|---|
| Ontology 五面 | §2.3 | 我方完整实现，多出治理（ChangeSet/双指纹/不可变版本） |
| Harness 十环 | §2.4 | 我方 7 环有实体 + 2 半 + 缺 Planning |
| FDE 六层架构 | §1.3 / §三 | 逐层映射到双仓 |
| 产品化飞轮 | §2.5 / §4.4 | 机制有、实证无 |
| 按业务效果付费 | §4.3 | 拍板有、代码无 |
