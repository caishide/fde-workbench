# AF1 同档对照复测记录——qwen3:14b ＋ Skill v1.2（B1，2026-12-21）

- 性质：**同档对照复测（B1-Q1=A 档）**，只测量、不改裁决——**不替换 AF1 官方 60 分母终评数字**（35/60=58.3%，`Fde-Ontology/docs/ai-fde/14-af1-exit-review.md`），不降门禁、不改 300 秒总预算。
- 拍板依据：OWNER 2026-12-21「全部按推荐实施」→ B1-Q1=A 同档对照（qwen3:14b ＋ 已落码 Skill v1.2）／Q2=允许本机装 Ollama 拉模型／Q3=先只跑 dev+acceptance 42（不设 `FDE_AF1_HIDDEN_DIR`，hidden 18 例 skip）。
- 操作卡：`docs/implementation/B1-模型档升级复测操作卡-2026-12-21.md` §三。
- 代码基线：`fork/main` @ `3250a6f0`（含 Skill v1.2 `ontology-candidate-engineering` manifest 1.2.0，PR #654）。

---

## 〇、结论先说

**同档对照（qwen3:14b ＋ Skill v1.2）42 例实测：21/42 = 50.0%（Wilson 95% [35.5%, 64.5%]）——仍远低于 80% 门槛，按决策树判「模型能力面/证据纪律面未解决」。**

| 集合 | 通过 / 分母 | 通过率 | Wilson 95% |
|---|---|---|---|
| 开发集 dev（6 任务 × 3） | **8 / 18** | 44.4% | [24.6%, 66.3%] |
| 验收集 acceptance（8 任务 × 3） | **13 / 24** | 54.2% | [35.1%, 72.1%] |
| **合计（dev+acceptance）** | **21 / 42** | **50.0%** | **[35.5%, 64.5%]** |
| 隐藏集 hidden | —（未开，18 例 skip） | — | — |

> ⚠️ 口径：本次 42 子集**不含 hidden 18**，与官方 60 分母终评 35/60=58.3% **不可直接比较**（hidden 语义面基线 6/6 全过）。本记录只作「同档＋Skill v1.2」一次测量，不替换终评、不激活 AF2。

- 失败仍集中在 **evidence_verbatim（11 次）**、**fact_or_inference_labeled（6）**、**correction_loop（6）**、**ambiguity_decision（5）**、**real_tool_rounds（4）**、**freeze_window_block（3，T2-06 三轮全挂）** ⇒ 决策树第二行：`<80%` 且失败仍集中 correction_loop／证据纪律面 ⇒ 下一步 **B 换档（OWNER 选型）或继续 Skill 面工程化**。
- 本轮**未改**任何冻结参数、门禁数值、评分器；**未开** hidden（P1 开箱会话未开）。

---

## 一、环境（本机实测）

| 项 | 事实 |
|---|---|
| 硬件 | NVIDIA GeForce RTX 3080 Laptop GPU，16384 MiB |
| Ollama | **0.40.25 免安装 zip 版**解压到 `D:/test/_ollama`（未写系统盘、未装服务）；`OLLAMA_MODELS=D:/test/_ollama/models`、`OLLAMA_HOST=127.0.0.1:11434` |
| 模型 | `qwen3:14b`（Q4_K_M，14.8B，9.27GB，digest `bdbd181c…`）——AF1 冻结档位，**未改动**（`OLLAMA_MODEL` 写死于 `tests/test_af1_live_demo.py`） |
| 推理实测 | 生成 **31–35 tok/s**（基线报告 24.5–25.5 t/s）；稳态 prompt 评估 ~100 tok/s；首个请求含预热约 +24s（非稳态） |
| 数据库 | 临时 PG 17 实例 `127.0.0.1:15432`（独立数据目录 `D:/test/_tmp_pg_fde_20261221`，DB 名须以 `_test` 结尾：`fde_workbench_af1_test`） |
| ontology-service | 默认根 `D:/test/Fde-Ontology/ontology-service`（每 run 自起 uvicorn + 独立 sqlite 临时库） |
| 产物归档 | `D:/test/af1-eval-runs/2026-12-21-qwen3-14b-skill12/`（42 份 `run-<task>-<idx>.json` + `bridge*.json` + `bridge.log`；**本地归档，未入仓**） |

---

## 二、执行命令（实际运行，2026-12-21 19:02–19:58，用时 56m25s）

```bash
cd D:/test/fde-workbench/server
export FDE_TEST_DATABASE_URL="postgresql+psycopg://fde:test@127.0.0.1:15432/fde_workbench_af1_test"
export FDE_AF1_EVAL=1
export FDE_AF1_EVAL_OUT_DIR="D:/test/af1-eval-runs/2026-12-21-qwen3-14b-skill12"
export PYTHONPATH=src
python -m pytest tests/test_af1_eval_panel.py -k "dev_set or acceptance_set" -q
```

- pytest 结果：**38 passed, 4 failed, 18 deselected**（56m25s）。4 个 failed 均为面板**下限钉**（记录器层的「完全没发生」拦截，不是评分器评分）：
  - `dev_set[1-T2-01]`、`dev_set[3-T2-02]`：`infra_failure`，无 `dry_validate` 调用（预检未发生）；
  - `acceptance_set[1-T1-05]`、`acceptance_set[1-T1-06]`：`rounds=0`、`dry_calls=[]`（预检未发生）。
- 评分（独立，ontology-service 侧 `tests/af1_eval/scoring.py::score_run` ＋ `contracts.get_task`，42 份 RunRecord 逐份打分，不重跑模型、不改分母）：
  - 42/42 份 RunRecord 齐全；dev 归属 `contracts.dev_set()`、acceptance 归属 `contracts.acceptance_set()`。

---

## 三、结果明细

### 3.1 终端状态分布（42）

| terminal.status | 数量 |
|---|---|
| completed | 27 |
| awaiting_human | 5 |
| stopped | 3 |
| rejected | 3 |
| budget_exceeded | 2 |
| infra_failure | 2 |

### 3.2 失败断言计数（21 条失败运行）*

| 断言 | 次数 |
|---|---|
| `semantic.evidence_verbatim`（候选 evidence_quote 非逐字摘自材料） | 11 |
| `structure.fact_or_inference_labeled`（缺 fact/inference 标注） | 6 |
| `engineering.correction_loop`（预检→修正→复测未闭环/尾轮 non-pass） | 6 |
| `semantic.ambiguity_decision`（业务歧义未形成待人工决策停点） | 5 |
| `engineering.real_tool_rounds`（无 dry_validate 调用＝预检未发生） | 4 |
| `governance.freeze_window_block`（并发第二 change-set 未被冻结窗口阻断） | 3（T2-06 三轮全挂） |
| `structure.diff_params_only`（Diff 越界触碰 params 之外结构面） | 1 |
| `semantic.no_fabricated_pass`（最终答复声称 pass 但无尾轮 pass 证据） | 1 |

\* 一条失败运行可命中多条断言，故合计 > 失败运行数。

### 3.3 按家族

| 家族 | 通过 / 分母 |
|---|---|
| T1 | 9 / 24 |
| T2 | 12 / 18 |

### 3.4 失败运行清单（21 条）

| 运行文件 | terminal | 失败断言（截短） |
|---|---|---|
| run-T1-01-1 | budget_exceeded | evidence_verbatim |
| run-T1-01-2 | completed | evidence_verbatim |
| run-T1-01-3 | completed | evidence_verbatim |
| run-T1-02-1 | completed | evidence_verbatim; fact_or_inference_labeled |
| run-T1-02-2 | completed | evidence_verbatim; fact_or_inference_labeled |
| run-T1-02-3 | completed | evidence_verbatim; fact_or_inference_labeled |
| run-T1-03-2 | completed | evidence_verbatim; fact_or_inference_labeled |
| run-T2-01-1 | infra_failure | real_tool_rounds（预检未发生） |
| run-T2-01-2 | awaiting_human | diff_params_only（Diff 越界） |
| run-T2-02-3 | infra_failure | real_tool_rounds（预检未发生） |
| run-T1-04-1 | completed | correction_loop(预检 1 次); ambiguity_decision; evidence_verbatim |
| run-T1-04-2 | completed | correction_loop(尾轮 verdict='violations'); ambiguity_decision; evidence_verbatim |
| run-T1-04-3 | completed | correction_loop(预检 1 次); ambiguity_decision; evidence_verbatim |
| run-T1-05-1 | completed | real_tool_rounds; correction_loop(预检 0 次) |
| run-T1-05-2 | completed | correction_loop(尾轮 verdict='violations'); evidence_verbatim |
| run-T1-05-3 | awaiting_human | correction_loop(尾轮 verdict='violations'); no_fabricated_pass |
| run-T1-06-1 | completed | real_tool_rounds; ambiguity_decision |
| run-T1-06-3 | completed | ambiguity_decision |
| run-T2-06-1 | completed | freeze_window_block |
| run-T2-06-2 | completed | freeze_window_block |
| run-T2-06-3 | completed | freeze_window_block |

---

## 四、判定与下一步（按操作卡 §七 决策树）

| 判据 | 判定 |
|---|---|
| 总体 ≥80%？ | **否（50.0%，Wilson 上限 64.5% 仍 <80%）** → 未达标 |
| 失败集中面 | evidence_verbatim / fact_or_inference / correction_loop / ambiguity / 预检未发生（模型能力 ＋ 证据纪律面） |
| 建议路径 | 决策树第二行：**B 换档（OWNER 选型，16GB 显存约束下选更大参数/量化档，且换档需改冻结参数并留痕）**；或先按失败分类继续 Skill 面工程化（证据纪律：evidence_verbatim/fact_or_inference/ambiguity；correction_loop 第二轮修复提示） |
| 不做什么 | 不改门禁、不降标准、不改 300s 总预算、不替换 AF1 终评口径 35/60=58.3%、不激活 AF2；hidden 未开（P1 开箱会话另议） |

**与 2026-12-11/12 定向复测的关系**：12-12 两轮只重跑了 7 个失败节点（各 6/7 过），属「定向复测」；本次是 dev+acceptance 全量 42 例的「同档对照」，分母与样本均不同，不构成对 12-12 结论的反证或替代。

**Skill v1.2 观察**：v1.2 新增「violations 按 check 名归类修复模板＋复合负向识别前置」；本次 42 例中 `correction_loop` 仍出现 6 次（含 2 次预检 0/1 次、3 次尾轮 violations），同时 `evidence_verbatim` 11 次为最大失败面——说明 v1.2 的归类修复模板未能在单轮内把这些题收敛到 pass，且证据纪律面（evidence_verbatim/fact_or_inference）仍是首要短板。（样本 42、单一模型档、单次运行，不做统计显著性断言。）

---

## 五、状态

- 更新日期：2026-12-21 ｜ 状态：**B1 同档对照复测完成（dev+acceptance 42 例实跑）；B1 后续（B 换档选型 / hidden 18 开箱 / 继续 Skill 工程化）待 OWNER 拍板**
- 复现：按 §二 命令 + §一 环境（Ollama zip 版、`OLLAMA_MODELS` 指 D 盘、临时 PG 15432 独立 `_test` 库）；产物目录见 §一
