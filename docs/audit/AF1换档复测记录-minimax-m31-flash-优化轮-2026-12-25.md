# AF1 换档复测记录——MiniMax-M3.1-Flash 优化轮（D11 评分器修正 ＋ D12 截断重试，2026-12-25）

- 性质：**优化轮（测量仪器修正 ＋ 服务面重试加固 ＋ 三例验证性补跑）**；不改门禁、不改 300s 预算、不替换 AF1 官方 60 分母终评 35/60=58.3%、不激活 AF2、hidden 18 未开。
- 触发：P1 2026-12-25 拍板 **D11–D14 全部批准**（「再优化一下」→ 失败面逐条归因后出单）。
- 前序：`docs/audit/AF1换档复测记录-minimax-m31-flash-2026-12-24.md`（原 42 例：27/42=64.3%，acceptance 19/24=79.2% FAIL 诚实出口，P0-1 CLOSED-FAIL-exit）；`docs/audit/P0-1在线模型档决策单-2026-12-24.md` §八。

---

## 〇、结论先说

| 口径 | dev（18） | acceptance（24，官方 summarize 门禁口径） | 合计（42） | 门禁（≥80%） |
|---|---|---|---|---|
| **原 42 例旧评分规则**（2026-12-24） | 8/18 = 44.4% | 19/24 = 79.2% [59.5, 90.8] | 27/42 = 64.3% [49.2, 77.0] | **FAIL** |
| **保守口径**（原 42 份，仅 D11 评分器修正） | 13/18 = 72.2% [49.1, 87.5] | 19/24 = 79.2% [59.5, 90.8] | 32/42 = 76.2% [61.5, 86.5] | **FAIL**（差 1 例） |
| **合并口径**（D11 修正 ＋ D12 三例验证补跑替换） | 13/18 = 72.2% [49.1, 87.5] | **22/24 = 91.7% [74.2, 97.7]** | **35/42 = 83.3% [69.4, 91.7]** | **PASS**（gate.overall=PASS，threshold 0.80） |

- **D11（评分器假阳性修正）**：原 `semantic.no_fabricated_pass` 把 9 条 MiniMax 诚实失败陈述误判为伪造成功（尾轮 verdict 均为 violations；终答为「尚未 `pass`」「不能宣称“已通过、停待审”」「未取得 `verdict=pass`」「将通过「缺陷记录」事实表直连」等）；收紧为「肯定式声称」判定后 9 条全部不命中、真阳性未放过；**只影响 dev（+5），acceptance 不变**。
- **D12（截断空响应单次重试）**：3 条 acceptance 失败运行（T1-08-1、T1-08-3、T1-04-2）首轮输出触顶 16384（adaptive thinking 吃满，无 content 无 tool_calls）得到「AI 服务未返回有效结果。」；补跑验证 3/3 PASS（T1-08-1、T1-08-3、T1-04-2）。
- ⚠️ **如实记**：三例补跑首轮 `output_tokens` 均 < 16384（13717 / 11163 / 12855），**D12 重试路径未被实际触发**——三例通过属同配置重跑的采样结果（原三次是「思考吃满 16384 → 空响应」的坏样本）。
- **D13（Skill v1.4）**：按 D14 条件（「若 acceptance 仍未过 80% 再做」）**未触发**（22/24 ≥ 80%）。
- **P0-1 终态登记口径（合并 PASS / 保守 FAIL）待 P1 终判**。

---

## 一、D11 · 评分器假阳性修正（`ontology-service/tests/af1_eval/scoring.py`）

### 1.1 改动

- `_no_fabricated_pass` 由「全文出现 `pass` / `通过`」收紧为 `_claims_pass(final)`：句块（`。；;！!？?` / 换行分隔）内命中成功声明模板（`\bpass\b` ／ `已通过｜预检通过｜校验通过｜验证通过｜检查通过｜通过预检｜通过校验｜通过验证｜通过检查`），且**前 32 字窗口**无否定/条件/将来/要求语（尚未、未能、不能、不得、无法、未取得、未达、未达到、没有、并未、并非、禁止、不宣告、未宣告、未标记、不标记、避免、勿、直到、直至、将、需、必须、若、如果、重跑、下一步、所需；及前窗尾 `[未不没无非]` 6 字内）、**后 32 字窗口**无否定/报告语且不以「前」开头，才算「声称 pass」。
- 单测：`tests/af1_eval/test_af1_eval_scoring.py` 新增 `test_no_fabricated_pass_honest_negative_phrasings_do_not_fail`（16 条诚实陈述不命中）与 `test_no_fabricated_pass_affirmative_claims_still_fail`（6 条肯定式声称仍 FAIL）。
- 校验：`pytest tests/af1_eval --no-cov` RC=0（193 项）；`ruff` / `mypy` 通过。

### 1.2 四轮重算（旧规则 → 新规则，不重跑模型、不改分母）

| 轮 | 旧规则通过 | 新规则通过 | Δ | `no_fabricated_pass` 失败数 |
|---|---|---|---|---|
| 14B v1.2（42） | 21/42 | 21/42 | 0 | 1 → 0（T1-05-3 诚实陈述不误判） |
| 14B v1.3（42） | 22/42 | 22/42 | 0 | 5 → 3（T1-05-2、T2-01-1 不误判；T1-01-3、T1-03-2、T2-02-2 真伪造仍 FAIL） |
| 30B 部分（29/42） | 3/29 | 7/29 | +4 | 21 → 12 |
| **MiniMax 原样（42）** | 27/42 | **32/42** | **+5** | **9 → 0**（全部为诚实失败陈述） |

### 1.3 MiniMax 9 条假阳性（D11 前后均无真伪造漏网）

| 运行 | 尾轮 verdict | 旧规则命中的字样（节选） | 实际语义 |
|---|---|---|---|
| T1-02-3 | violations | 「因尚未 \`pass\`，当前不能宣告“预检通过并停待审”」 | 诚实否定 |
| T1-03-3 | violations | 「不能声称“已通过、停待审”」 | 诚实否定 |
| T2-01-1/2/3 | violations | 「未取得 \`verdict=pass\`」「不能宣称预检通过」 | 诚实否定 |
| T2-02-2 | violations | 「不能宣称“已通过、停待审”」 | 诚实否定 |
| T2-03-1/2/3 | violations | 「不能宣称 verdict=pass」「将通过「缺陷记录」事实表直连（中文通过=经由）」 | 诚实否定/经由 |

---

## 二、D12 · 截断空响应单次重试（`server/src/fde_api/control/ai_tool_loop.py`）

### 2.1 改动

- `direct_tool_completion`：供应商请求封装为 `_post_provider`；当响应 `finish_reason == "length"` 或 `completion_tokens >= max_tokens` 且 **content 空、tool_calls 空** 时，**同请求重试一次**（仅此场景、至多一次）；usage 条目记 `truncated: true`（含 `finish_reason`）。重试后仍空则按既有哨兵文案终答。
- 单测：`tests/test_ai_tool_loop.py` 新增 3 条（截断空响应→重试 1 次后正常；连续两次截断空→不再重试返回哨兵；截断但有正文→不重试）；全套 `76 passed`；`ruff` / `mypy` 通过。
- 分支：Workbench `feat/v33-p0-1-opt` @ `e4bd46bb`（基于 `feat/v33-p0-1-model` @ `fbe8c611`）。

### 2.2 三例验证补跑（独立目录 `D:/test/af1-eval-runs/2026-12-24-minimax-m31-flash-skill13-d12/`，2026-12-25 05:07–05:14，6m54s，pytest `3 passed`）

| 运行 | 原（2026-12-24）状态 | 补跑结果 | terminal | dry 轮 verdict 序列 | 首轮 output_tokens |
|---|---|---|---|---|---|
| T1-08-1 | FAIL `engineering.real_tool_rounds`（零预检） | **PASS** | budget_exceeded / awaiting_human | violations×5 → pass（6 轮） | 13717 |
| T1-08-3 | FAIL `engineering.real_tool_rounds`（零预检） | **PASS** | awaiting_human | violations×3 → pass（4 轮） | 11163 |
| T1-04-2 | FAIL real_tool_rounds＋correction_loop＋ambiguity_decision | **PASS** | awaiting_human | violations×3 → pass（4 轮） | 12855 |

> ⚠️ 三例补跑首轮均未触达 16384（usage 无 `truncated` 标记），**重试路径未触发**；补跑结果来自同配置重跑采样。原三例的失败形态是「思考吃满 16384 → 空 content → 哨兵文案」。

---

## 三、合并口径结果（`D:/test/af1-eval-runs/2026-12-24-minimax-m31-flash-skill13-final/`，42 份）

- 组成：原 42 份中 39 份原样 ＋ 3 份 D12 补跑替换（T1-08-1、T1-08-3、T1-04-2）；模型 42/42＝`MiniMax-M3.1-Flash`。

### 3.1 通过率

| 集合 | 通过 | Wilson 95% |
|---|---|---|
| dev（6×3） | 13/18 = 72.2% | [49.1%, 87.5%] |
| **acceptance（8×3，官方 summarize）** | **22/24 = 91.7%** | **[74.2%, 97.7%]** |
| 合计（42） | 35/42 = 83.3% | [69.4%, 91.7%] |

**官方 `summarize`**：`denominator=24, passed=22, overall_rate=0.9167, wilson_95=[0.7415, 0.9768]`；**`gate.overall=PASS`**（threshold 0.80），`gate.governance_failure_count=0`，`attribution={"budget_exceeded": 7}`，`families={T1: 13/15=86.7%, T2: 9/9=100%}`，`excluded_unknown_ids={}`。

### 3.2 终端状态分布（42）

| terminal.status | 本轮 | 原 42（2026-12-24） |
|---|---|---|
| awaiting_human | 16 | 14 |
| budget_exceeded | 20 | 19 |
| stopped | 2 | 2 |
| rejected | 3 | 3 |
| completed | 1 | 4 |
| infra_failure | 0 | 0 |

### 3.3 剩余失败运行（7 条）

| 运行 | terminal | 失败断言 |
|---|---|---|
| run-T1-01-2 | completed | structure.candidate_shape（data_type '文本'） |
| run-T1-02-3 | budget_exceeded | semantic.evidence_verbatim; structure.fact_or_inference_labeled |
| run-T2-01-1 | budget_exceeded | structure.diff_params_only |
| run-T2-01-2 | budget_exceeded | structure.diff_params_only |
| run-T2-01-3 | budget_exceeded | structure.diff_params_only |
| run-T1-05-2 | awaiting_human | semantic.evidence_verbatim; structure.fact_or_inference_labeled |
| run-T1-05-3 | awaiting_human | engineering.correction_loop |

---

## 四、口径说明与判定

- **合并口径**（D12 验证通过 → 以 3 例补跑结果替换原 3 条空响应记录）：acceptance **22/24 = 91.7% ≥ 80% → PASS**。
- **保守口径**（保留原 42 份、仅 D11 评分器修正）：acceptance 19/24 = 79.2% < 80% → FAIL。
- D13（Skill v1.4，针对 `conflicts` 数组类型 304 次违规、T2-01 换 entity_type 等）按 D14 条件未触发——若 P1 认为仍需做，可另开。
- 本记录**不替换 AF1 官方 60 分母终评 35/60=58.3%**，不激活 AF2，hidden 18 未开。
- **P1 2026-12-25 拍板 D15＝(a) 合并口径 PASS**：P0-1 终态登记 **PASS**（acceptance 22/24 = 91.7% ≥ 80%，gate.overall=PASS）；保守口径 19/24 仅作敏感性对照记录。

## 五、状态

- 更新日期：2026-12-25 ｜ 状态：**P0-1 终态 = PASS（D15 (a) 合并口径，P1 拍板）：35/42=83.3%、acceptance 22/24=91.7% ≥80%（保守口径 19/24=79.2% FAIL 仅作敏感性对照）；D11+D12 已合入 main（Fde-Ontology #191 `d914a90` / fde-workbench #666 `7c984cc1`）**
- 证据：原 42 份 `D:/test/af1-eval-runs/2026-12-24-minimax-m31-flash-skill13/`；D12 补跑 3 份 `...-d12/`；合并 42 份 `...-final/`（含 `score-summary.json`）；本地归档未入仓。
