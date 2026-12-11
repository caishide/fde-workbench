"""S-SERV A 案（批5 决策单，2026-11-18 P1「全部批准」）：手动工具调用档的
请求构造与响应解析。

评测实证（docs/ai-fde/09 §4.2 四轮决定性探测）：Ollama 系 serving 的原生
工具解析器对结构破损的 tool-call JSON **静默整段吞**（token 记账在、零
emission、done=stop）——即 v1 35% 空返的本质；qwen3 在复杂候选上产出
破损 JSON（多处未闭合 ``{`` + 收尾漏 closer）的概率可观。手动档把工具
调用降到**文本面**：剥 ``tools``、格式指令随 system 注入、响应按
``<tool_call>`` 文本块自解析（tolerant 链：直解析→括号平衡修复→尾逗号
清理）——文本面永不被 serving 解析器吞；破损可见、可修、计入测量。

循环/审批/审计面零变化（ai_tool_loop 消费本模块的纯函数输出，兼容形
``tool_calls`` 与原生响应同构）。
"""
from __future__ import annotations

import json
import re
from typing import Any

_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([\]}])")


def tool_format_instruction(tool_schemas: list[dict[str, Any]]) -> str:
    """随 system 注入的格式指令：列出工具清单 + ``<tool_call>`` 块格式。

    工具 schema 以紧凑 JSON 随列（模型据此生成 name/arguments）——描述
    文本本身已按批5 G2 前置收口（无内嵌 JSON 示例，≤300 字符）。
    """
    lines = [
        "你可以使用下方列出的工具。需要调用工具时，只输出一个工具调用块，格式：",
        '<tool_call>{"name": "工具名", "arguments": {实参对象}}</tool_call>',
        "块外不要附加任何文字；工具结果会以 tool 消息回填后再继续。",
        "不需要工具时，直接用一两句话回答。",
        "可用工具：",
    ]
    for schema in tool_schemas:
        function = (schema.get("function") or {}) if isinstance(schema, dict) else {}
        name = str(function.get("name") or "")
        if not name:
            continue
        description = str(function.get("description") or "")
        parameters = function.get("parameters") or {}
        line = f"- {name}: {description}"
        props = (parameters or {}).get("properties") or {}
        if props:
            # 类型提示随列（v3 作废根因修复：只列参数名丢了 array 等类型
            # 信息，模型把 proposed_json 输出成字符串被 gateway 422——
            # 结构形状提示是实参形态正确的必要条件）
            parts = []
            for key, spec in props.items():
                type_hint = ""
                if isinstance(spec, dict):
                    type_hint = str(spec.get("type") or "")
                    if type_hint == "array":
                        items = spec.get("items") or {}
                        item_type = str(items.get("type") or "")
                        type_hint = f"array of {item_type}" if item_type else "array"
                parts.append(f"{key}({type_hint})" if type_hint else str(key))
            line += "；参数(类型): " + ", ".join(parts)
        lines.append(line)
    return "\n".join(lines)


def _repair_json_brackets(raw: str) -> str | None:
    """括号栈扫描修复：错配 closer 前插入期望 closer（可多层）；结尾补齐
    未闭合括号与截断字符串。

    qwen3 实测破损形态（docs/ai-fde/09 §4.2）：多处多余未闭合 ``{`` +
    收尾漏 closer——修复=逐字符重构造输出，错配 closer 处先闭掉栈顶的
    多余 opener（插入其 closer）直到栈顶与本 closer 匹配。修复失败
    （closer 无对应 opener）返回 None——由调用方走 tolerant 链下一跳
    或降级，不伪造成功。
    """
    stack: list[str] = []
    out: list[str] = []
    in_str = False
    esc = False
    expected = {"}": "{", "]": "["}
    closes = {"{": "}", "[": "]"}
    for ch in raw:
        if esc:
            out.append(ch)
            esc = False
            continue
        if in_str:
            out.append(ch)
            if ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
        elif ch in "{[":
            stack.append(ch)
            out.append(ch)
        elif ch in "}]":
            want = expected[ch]
            # 错配：先插入 closers 闭掉栈顶多余 opener（可多层），
            # 直到栈顶与本 closer 匹配；栈空则本 closer 无主 → 修复失败
            while stack and stack[-1] != want:
                if next((c for c in reversed(out) if not c.isspace()), None) == stack[-1]:
                    return None  # 截断的空容器没有内容证据，不把它补成工具实参
                out.append(closes[stack.pop()])
            if not stack:
                return None
            stack.pop()
            out.append(ch)
        else:
            out.append(ch)
    if in_str:
        out.append('"')
    # 补齐剩余未闭合括号（收尾漏 closer 形态）
    out.extend(closes[opener] for opener in reversed(stack))
    return "".join(out)


# 语法感知扫描里的「非标量字符」：结构符、引号与空白（其余归数字/字面量标量）
_SCALAR_BOUNDARY = frozenset('{}[],:" \t\r\n')


def _repair_json_grammar(raw: str) -> str | None:
    """语法感知修复（tolerant 链末跳）：补 ``_repair_json_brackets`` 认不出的
    一类破损——**对象数组的元素漏掉自身 closer**（qwen3 实测形态：2026-12-10
    全量 60 runs 的 5 份解析双败残文中 4 份）::

        {"proposed_json": [{"op": "update", "payload": {...}}, {"entity_key": ...
                                                        ^ 元素对象没闭

    元素在 payload 的 ``}`` 之后直接接 ``,{``（下一个元素）或 ``]``（数组
    收尾）。括号栈修复只认「闭括号错配」与「结尾缺闭合」——``,{`` 处括号数
    并不错配，非法的是 JSON 语法位（对象成员分隔之后只能是 ``"键"``），故
    既有四跳全败。修法＝该位置补一个 ``}``：不增删不改任何内容，且是唯一
    不造数据的修法（另一条路是在 ``{`` 前补键名——凭空造键，不做）。

    只在「对象处于成员分隔位 ∧ 父容器是数组 ∧ 逗号后紧跟 ``{``」时补，
    收尾 ``]`` 撞上未闭元素同理；其余任何语法异常（键后缺值、提前闭合后
    追加成员、尾逗号、空容器未闭……）一律返回 None——交回调用方走重试/
    降级，不伪造成功。
    """
    out: list[str] = []
    stack: list[str] = []
    # 与 stack 对齐的语法位：对象 key→colon→value→done；数组 value→done
    state: list[str] = []
    in_str = in_scalar = esc = False

    def finish_scalar() -> bool:
        nonlocal in_scalar
        if not in_scalar:
            return True
        in_scalar = False
        if not state:
            return False  # 裸标量落在根上（非对象）
        state[-1] = "done"
        return True

    def close_top() -> None:
        stack.pop()
        state.pop()
        if state:
            state[-1] = "done"

    for index, ch in enumerate(raw):
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                if not state or state[-1] not in ("key", "value"):
                    return None
                state[-1] = "colon" if state[-1] == "key" else "done"
            continue
        if ch == '"':
            if not finish_scalar():
                return None
            in_str = True
        elif ch not in _SCALAR_BOUNDARY:
            if not in_scalar:
                if not state or state[-1] != "value":
                    return None
                in_scalar = True
        elif not finish_scalar():
            return None
        elif ch.isspace():
            pass
        elif ch in "{[":
            if state and state[-1] != "value":
                return None
            stack.append(ch)
            state.append("key" if ch == "{" else "value")
        elif ch in "}]":
            if not stack:
                return None
            # 末跳只补数组直接元素的 }，不处理其他类型的错配。
            if (ch == "]" and stack[-2:] == ["[", "{"] and state[-1] == "done"):
                out.append("}")
                close_top()
            if not stack or stack[-1] != ("{" if ch == "}" else "["):
                return None
            opened = next((c for c in reversed(out) if not c.isspace()), "")
            if state[-1] != "done" and opened != stack[-1]:
                return None  # 非空容器停在成员位（尾逗号/缺值）——不修
            close_top()
        elif ch == ",":
            if not stack:
                return None
            if stack[-1] == "{" and state[-1] == "done":
                if (len(stack) >= 2 and stack[-2] == "["
                        and raw[index + 1:].lstrip().startswith("{")):
                    out.append("},")  # 元素漏 closer：先闭元素，逗号归数组
                    close_top()
                    state[-1] = "value"
                    continue
                state[-1] = "key"
            elif stack[-1] == "[" and state[-1] == "done":
                state[-1] = "value"
            else:
                return None
        else:  # ":"
            if not stack or stack[-1] != "{" or state[-1] != "colon":
                return None
            state[-1] = "value"
        out.append(ch)
    if in_str or not finish_scalar() or stack:
        return None  # 末跳不猜测截断字符串或文件尾缺失的结构
    repaired = "".join(out)
    try:
        data = json.loads(repaired)
    except (ValueError, RecursionError):
        return None
    return repaired if isinstance(data, dict) else None


def json_loads_tolerant(
    raw: str, repairs: list[str] | None = None
) -> dict[str, Any] | None:
    """tolerant 解析链：直解析 → 括号修复 → 尾逗号清理 → 组合 → 语法感知修复。

    全败返回 None（不抛、不伪造）；调用方据 None 走重试/降级。
    ``repairs``（可选留痕）：非直解析的一跳成功时追加该跳名字——破损可见、
    计入测量（评测桥据此落 bridge.log）。
    """
    attempts: list[tuple[str, str]] = [("direct", raw)]
    repaired = _repair_json_brackets(raw)
    if repaired is not None:
        attempts.append(("brackets", repaired))
    trailing = _TRAILING_COMMA_RE.sub(r"\1", raw)
    if trailing != raw:
        attempts.append(("trailing_comma", trailing))
    if repaired is not None:
        combined = _TRAILING_COMMA_RE.sub(r"\1", repaired)
        if combined != repaired:
            attempts.append(("brackets+trailing_comma", combined))
    for stage, attempt in attempts:
        try:
            data = json.loads(attempt)
        except (ValueError, RecursionError):
            continue
        if isinstance(data, dict):
            if repairs is not None and stage != "direct":
                repairs.append(stage)
            return data
    grammar = _repair_json_grammar(raw)
    if grammar is None:
        return None
    if repairs is not None:
        repairs.append("grammar")
    return json.loads(grammar)  # _repair_json_grammar 已验证为 JSON 对象


def parse_tool_call_blocks(
    text: str, repairs: list[str] | None = None
) -> tuple[list[dict[str, Any]], str]:
    """从模型文本中解析全部 ``<tool_call>`` 块 → 兼容形 tool_calls。

    返回 ``(calls, residue)``：calls 元素与原生响应 ``tool_calls`` 同构
    （``{"id","type","function":{"name","arguments(json-str)"}}``）；
    residue=块外文本（块解析失败时保留原文，不伪造成功）。
    ``repairs``（可选留痕）：经修复才解析成功的块，追加所用修复跳名。
    """
    calls: list[dict[str, Any]] = []

    def _replace(match: re.Match[str]) -> str:
        stages: list[str] = []
        data = json_loads_tolerant(match.group(1), stages)
        if data is None:
            return match.group(0)  # 保留原文：破损可见、计入测量
        name = str(data.get("name") or "")
        if name:
            if repairs is not None:
                repairs.extend(stages)
            calls.append({
                "id": f"manual_call_{len(calls)}",
                "type": "function",
                "function": {
                    "name": name,
                    "arguments": json.dumps(data.get("arguments") or {}, ensure_ascii=False),
                },
            })
            return ""
        return match.group(0)

    residue = _TOOL_CALL_RE.sub(_replace, text)
    return calls, residue
