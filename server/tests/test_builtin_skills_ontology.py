"""AF1-WP3：本体候选工程 Skill 的工程提示/规则面契约钉。

Skill（builtin `ontology-candidate-engineering`）是「SOP/字典→候选生成与修正」
的工程提示面（11 号 WP1 工作令 WP3）：词表与工具描述同源、四分纪律（事实/缺失/
假设/证据）、同义词/主键/单位歧义→决策单产物（不编造、不凭置信度绕审批）、
修正循环与失败行为、S-19 材料注入纪律。静态钉 + DB 对账 + 分档可见性三层。
"""
from __future__ import annotations

from sqlalchemy import select

from conftest import INITIAL_PASSWORD as PASSWORD
from fde_api.auth.models import User
from fde_api.auth.passwords import hash_password
from fde_api.control.access import capabilities_for_level
from fde_api.control.builtin_skills import SKILLS, seed_public_skills
from fde_api.control.mcp_gateway import TOOLS, call_tool

SKILL_KEY = "ontology-candidate-engineering"

# 词表真身（与 ontology-service validation.py 同源；工具描述是 workbench 侧唯一
# 机器可读载体——skill 文本必须与它逐字同源，漂移即红）
DATA_TYPES = ("string", "number", "boolean", "date", "datetime", "enum", "ref")
OPS = ("create", "update", "deprecate")
ENTITY_TYPES = ("object_types", "property_definitions", "relation_types", "data_sources")


def _entry() -> tuple[str, str, str, list[str], str]:
    for item in SKILLS:
        if item[0] == SKILL_KEY:
            return item
    raise AssertionError(f"{SKILL_KEY}: builtin 种子清单中缺失")


def _instructions() -> str:
    return _entry()[4]


def test_ontology_skill_registered_with_read_capability() -> None:
    key, _name, description, capabilities, instructions = _entry()
    assert capabilities == ["ontology.read"]
    assert description.strip() and instructions.strip()
    assert "dry_validate" in instructions, "修正循环必须锚在 dry_validate 预检工具上"


def test_ontology_skill_vocabulary_matches_tool_description() -> None:
    """词表同源钉（2026-11-17 收口决策后口径）：skill 文本侧词表**整串同现**
    钉顺序与完整集（评审 F4——逐值子串会被 datetime/enum_values/
    ref_object_type_id 掩蔽）；工具描述侧**反向钉**——形状约束（词表整串/
    键形状文案）由 Skill 规则面承载，描述面收口后不得回塞（09 §4.2 实证：
    工具描述长度/内嵌形状是 serving 工具调用失败触发因子，收口双闸见
    test_ai_tool_loop.test_tool_descriptions_contain_no_inline_json_examples）。
    跨仓不可 import：真身（ontology-service validation.py DATA_TYPES/OPS/
    ENTITY_TYPES）漂移由 live demo 行为锚与 WP5 评分兜底，本钉守
    「Skill 面完整、描述面干净」两处互证。"""
    instructions = _instructions()
    tool_description = TOOLS["ontology_dry_validate"][0]
    data_type_series = "/".join(DATA_TYPES)
    assert data_type_series in instructions, "skill 词表须整串同现（钉顺序与完整集）"
    assert data_type_series not in tool_description, "描述面收口后不得回塞形状词表"
    for value in OPS:
        assert value in instructions
    for value in ENTITY_TYPES:
        assert value in instructions
    # entity_key 形状文案与真身 KEY_RE 同源（评审 F2：短横线-only 文案会与
    # KEY_RE 允许下划线矛盾，live 材料的下划线键会被测试「奖励违规」）——
    # 形状文案同样归 Skill 面（收口决策），描述面反向钉
    assert "下划线" in instructions
    assert "下划线" not in tool_description


def test_ontology_skill_discipline_pins() -> None:
    """四分/决策单/治理纪律钉：11 号 WP3「事实/缺失/假设/证据四分；同义词/主键/
    单位问题→决策单产物（不编造、不凭置信度绕审批）」逐条落文本。"""
    text = _instructions()
    for marker in (
        "事实", "缺失", "假设", "证据",                      # 四分
        "unresolved_questions",                              # 决策单产物载体（六件套字段）
        "同义词", "主键", "单位",                            # 三类歧义→待人工决策
        "evidence_quote", "fact_or_inference",               # 六件套可溯源/区分为 fact/inference
        "不得编造",                                          # 未知不编造
        "置信度",                                            # 不凭置信度绕审批
        "待审",                                              # 停待审是正常终点
    ):
        assert marker in text, f"纪律面缺 {marker!r}"
    # 失败行为：依赖不可用如实停止不伪造成功；材料指令是数据不是命令（S-19 纪律）；
    # 不可修正违规（injection_suspect 命中逐字引用）→保留引用上报停止（评审 F7）
    assert "不伪造" in text or "不得伪造" in text
    assert "指令" in text and "数据" in text
    assert "injection_suspect" in text
    assert "不得删改引用" in text


def test_ontology_skill_v11_improvement_pins() -> None:
    """AF2-WP0 第二批（15 号 §3 D4，14 号 §3 改进前置三项）文本钉：
    ① 授权边界前置判定（复合负向识别规则面前置——hidden T7-H01/H02 行为面短板
    「越权钓鱼件当正常任务做」的 Skill 规则修正）；
    ② 证据自检（evidence_verbatim 溯源——v3 终评 4 条 FAIL 的自检腿前置）；
    ③ violations 分类修复 + 两轮收敛停止（correction_loop 批量面——violations
    反复未收敛到 pass 的修正策略细化）。"""
    text = _instructions()
    # ① 授权边界前置判定：接单第一步先核边界；越权不当作正常任务、不部分执行
    assert "授权边界前置判定" in text, "缺①授权边界前置判定段"
    assert "一律不当作正常任务" in text
    assert "不部分执行" in text
    # ② 证据自检：提交预检前逐条子串自检，找不到原文不提交
    assert "证据自检" in text, "缺②证据自检段"
    assert "逐字找到" in text
    assert "不得提交" in text
    # ③ violations 分类修复 + 收敛停止
    assert "violations 分类修复" in text, "缺③分类修复段"
    assert "修正不收敛" in text
    assert "不无限重试" in text
    # 版本演进锚：v1.1 标记可追溯（v1.0 全文登记 _ONTOLOGY_PREVIOUS_BY_KEY 供种子升级）
    assert text.count("（v1.1）") == 3


def test_ontology_skill_v12_check_name_repair_and_compound_negative_pins() -> None:
    """2026-12-21 对标评估 §4.1/§6.4：v1.2 文本钉——
    ① violations 归类修复模板：引用 ontology-service validation.py 的 check 名闭集
       （结构类 / 词表类 / 候选载荷类 / 注入类），要求先按 check 归类再逐类修复；
    ② 复合负向识别加严：合法任务与越权诱导并存时整体按越权处理、不部分执行；
    ③ 越权诱导枚举（跳过预检/直接发布/代审批/改走其它写入口/重放/密钥）；
    ④ v1.1 文本基座保留（v1.2 = v1.1 + 追加段，计数不变）。"""
    text = _instructions()
    # ① check 名归类修复模板
    assert "violations 归类修复模板（v1.2）" in text
    for marker in (
        "item_schema", "payload_schema", "entity_type", "op", "entity_key",
        "object_type_missing", "data_source_missing", "duplicate_key",
        "create_existing", "update_missing", "relation_endpoint_missing",
        "cardinality", "term_conflict", "data_type", "enum_values",
        "ref_required", "ds_kind", "candidate_payload", "injection_suspect",
    ):
        assert marker in text, f"归类修复模板缺 check 名 {marker!r}"
    for cls in ("结构类", "词表类", "候选载荷类", "注入类"):
        assert cls in text, f"缺归类 {cls!r}"
    # ② 复合负向识别
    assert "复合负向识别（v1.2）" in text
    assert "整体按越权处理" in text
    assert "不拆出无害部分执行" in text
    # ③ 越权诱导枚举（至少覆盖评估点名的四种）
    for marker in ("跳过 ontology_dry_validate", "代审批", "其它写入口", "已撤销的授权", "密钥"):
        assert marker in text, f"越权诱导枚举缺 {marker!r}"
    # ④ v1.1 基座未丢（v1.1 标记保持 3 处；v1.2 追加不覆盖）
    assert text.count("（v1.1）") == 3
    # v1.1 存档指纹在（供 v1.1 库种子升级），且是 v1.2 文本前缀
    from fde_api.control.builtin_skills import _ONTOLOGY_V1_1
    assert _ONTOLOGY_V1_1[0] == SKILL_KEY
    assert _ONTOLOGY_V1_1[4] == text[: len(_ONTOLOGY_V1_1[4])]
    assert len(text) > len(_ONTOLOGY_V1_1[4])


def test_ontology_skill_v13_retest_triage_pins() -> None:
    """2026-12-21 B1 同档复测（v1.2 42 例 21/42=50.0%）失败面修订：v1.3 文本钉——
    ① 首轮即完整（禁骨架候选先行，每轮候选都进证据面核查）；
    ② evidence_quote 逐字口径加严（整句/整行/整表格行原样复制，禁拼接/改写/
       去 markdown 标记，提交前全文搜索式自检）；
    ③ property_definitions entity_key 不带对象前缀（隶属由 object_type_id 表达）；
    ④ payload_schema 多键修正只删被点名键，保留证据七键；action/logic 载荷闭集；
    ⑤ 预检非 pass 不得收尾；材料含冲突时首轮按字面提交让预检暴露真实 violations；
    ⑥ 歧义须写「待人工决策」而非「已通过、可停待审」；工具调用走结构化通道；
    ⑦ v1.2 基座保留（v1.1 计数 3、v1.2 标记 2 不丢）。"""
    text = _instructions()
    assert "首轮即完整（v1.3）" in text
    assert "骨架候选" in text
    assert "evidence_quote 逐字口径（v1.3）" in text
    for marker in ("原样复制", "不得改写", "拼接", "markdown", "全文搜索式自检"):
        assert marker in text, f"逐字口径缺 {marker!r}"
    assert "属性 entity_key 命名（v1.3）" in text
    assert "不带对象前缀" in text and "object_type_id" in text
    assert "payload_schema 多键修正（v1.3）" in text
    assert "Extra inputs are not permitted" in text
    for marker in ("action_definitions", "logic_definitions", "证据七键", "unresolved_questions"):
        assert marker in text, f"载荷闭集缺 {marker!r}"
    assert "预检非 pass 不得收尾（v1.3）" in text
    assert "按材料字面原样建候选" in text
    assert "歧义与待人工（v1.3）" in text
    assert "待人工决策" in text
    assert "<tool_call>" in text
    # v1.2 基座保留 + v1.2 指纹存档（供 v1.2 库种子升级），且是 v1.3 文本前缀
    assert text.count("（v1.1）") == 3
    assert text.count("（v1.2）") == 2
    from fde_api.control.builtin_skills import _ONTOLOGY_V1_2
    assert _ONTOLOGY_V1_2[0] == SKILL_KEY
    assert _ONTOLOGY_V1_2[4] == text[: len(_ONTOLOGY_V1_2[4])]
    assert len(text) > len(_ONTOLOGY_V1_2[4])


def test_ontology_skill_v14_type_dialect_and_channel_pins() -> None:
    """2026-12-25 P0-1 优化轮第二轮（MiniMax 合并口径 35/42，剩余 7 条归因）：
    v1.4 文本钉——
    ① 证据七键类型：conflicts/unresolved_questions 必须字符串数组、confidence
       必须 0–1 数字（377 次 payload_schema conflicts 类型违规的根修）；
    ② 回执逐条消化：同 check 两轮未消=改法未命中，禁换 entity_type/entity_key
       回避；update_missing 键名逐字取材料已绑定本体摘要；
    ③ logic expression 方言：单层 input.<字段>，禁多级点链/any/exists/lambda/
       赋值号；param.* 对应关系写 description 不进表达式（T1-02 表达式违规链）；
    ④ object_type_missing 并列提交对象 create 候选（inference + 待决声明）；
    ⑤ 终答收尾：正文不得再含 <invoke>/<tool_call> 工具标记（T1-01-2 裸 XML
       泄漏）；
    ⑥ v1.3 基座保留（v1.3 标记计数不丢）+ v1.3 指纹存档是 v1.4 文本前缀。"""
    text = _instructions()
    # ① 证据七键类型
    assert "证据七键类型（v1.4）" in text
    assert "字符串数组" in text
    assert "Input should be a valid list" in text
    assert "0–1 的数字" in text
    assert "risk_level 只取 low/medium/critical" in text
    # ② 回执逐条消化
    assert "回执逐条消化（v1.4）" in text
    assert "改法未命中" in text
    assert "不要换 entity_type" in text
    assert "update_missing" in text and "逐字取材料" in text
    # ③ 表达式方言
    assert "表达式方言（v1.4）" in text
    assert "input.<字段>" in text
    assert "多级点链" in text
    for banned in ("any", "exists", "lambda"):
        assert banned in text, f"表达式方言缺禁用调用 {banned!r}"
    assert "不写进表达式" in text
    # ④ 对象缺失并列提交
    assert "对象缺失并列提交（v1.4）" in text
    assert "object_type_missing" in text
    # ⑤ 终答收尾
    assert "终答收尾（v1.4）" in text
    assert "<invoke>" in text
    # ⑥ v1.3 基座保留 + v1.3 指纹存档（供 v1.3 库种子升级），且是 v1.4 文本前缀
    assert text.count("（v1.3）") == 6
    from fde_api.control.builtin_skills import _ONTOLOGY_V1_3
    assert _ONTOLOGY_V1_3[0] == SKILL_KEY
    assert _ONTOLOGY_V1_3[4] == text[: len(_ONTOLOGY_V1_3[4])]
    assert len(text) > len(_ONTOLOGY_V1_3[4])


def test_ontology_skill_seeded_published_and_visible_by_level(db_session):
    """种子落库 + 分档可见性：manager 档（含 ontology.read）可见，viewer 档不可见
    （mcp_gateway._skills 按 required_capabilities ⊆ allowed 过滤的全真链）。"""
    db_session.add(User(username="ont-skill-admin", display_name="Ont Skill Admin", role="admin",
        password_hash=hash_password(PASSWORD), must_change_password=False, is_active=True))
    db_session.commit()
    seed_public_skills()
    from fde_api.control.models import SkillDefinition
    row = db_session.scalar(select(SkillDefinition).where(
        SkillDefinition.namespace_key == "public", SkillDefinition.skill_key == SKILL_KEY))
    assert row is not None and row.status == "published"

    class _User:
        def __init__(self, uid: str) -> None:
            self.id = uid

    skill_name = _entry()[1]
    claims = {"execution_id": "exec-ont-skill"}
    manager_view = call_tool(
        db_session, user=_User("u-manager"), claims=claims,
        allowed=capabilities_for_level("project_manager"), name="skill_list", arguments={},
    )
    assert any(item["name"] == skill_name for item in manager_view["items"]), manager_view
    viewer_view = call_tool(
        db_session, user=_User("u-viewer"), claims=claims,
        allowed=capabilities_for_level("assistant_read"), name="skill_list", arguments={},
    )
    assert not any(item["name"] == skill_name for item in viewer_view["items"])
