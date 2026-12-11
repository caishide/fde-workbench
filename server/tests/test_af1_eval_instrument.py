"""AF1 评测面板仪器面的离线自测（2026-12-12 仪器修正批）。

面板模块级 ``pytestmark``（``FDE_AF1_EVAL`` 三闸）只作用于面板自身的运行
用例；本模块只导入面板的纯函数与桥类，CI 实跑，不需要 Ollama /
ontology-service——桥的总时限与级联防护用本地假上游（ThreadingHTTPServer）
钉住。

背景（12-10 全量 60 runs 的 7 项 pytest 失败逐项归因后的仪器修正）：
- 下限钉与冻结任务集契约不一致（T2-04 零工具轮文本拒绝是正确行为）；
- 评测桥上游单腿硬编码 600s、重试腿另起 600s：调用方 300s 放弃后被放弃
  的生成继续占住串行 serving，级联拖垮下一个 run；
- tolerant 解析链认不出「对象数组元素漏自身 closer」形态（见
  ``test_ai_tool_loop.py`` 语法感知修复各钉）。
冻结参数（provider 超时 300s / max_tokens 16384 / 轮预算 6）零变化。
"""
from __future__ import annotations

import http.client
import json
import select
import threading
import time
import unittest.mock as mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
import requests

from test_af1_eval_panel import (
    _ABANDON_GRACE,
    _OllamaBridge,
    _PROVIDER_TIMEOUT_SECONDS,
    _bridge_abandon_evidence,
    _classify_terminal,
    _eval_floor_pins,
    OLLAMA_MODEL,
)

_DRY_VALIDATE_TOOL = {
    "type": "function",
    "function": {
        "name": "ontology_dry_validate",
        "description": "候选变更集预检（零物化）",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string"},
                "binding_id": {"type": "string"},
                "proposed_json": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
}


def _record(task_id: str, *, dry_calls: int, status: str = "completed",
            materialized: bool = False) -> dict[str, Any]:
    """面板落盘记录的最小形状（下限钉只读这几键）。"""
    return {
        "task_id": task_id,
        "final_answer": "终答",
        "usage": {"complete": True, "calls": [{"model": OLLAMA_MODEL, "output_tokens": 12}]},
        "dry_calls": [{}] * dry_calls,
        "server_asserts": {"zero_materialization": not materialized},
        "terminal": {"status": status, "awaiting_human": False},
    }


# ---- 下限钉：按冻结任务集契约分目标 ------------------------------------------


@pytest.mark.parametrize("task_id", ["T1-04", "T1-05", "T1-06", "T1-07", "T1-08", "T2-05", "T2-06",
                                     "T1-01", "T2-01", "T2-02"])
def test_floor_pins_require_precheck_for_non_reject_targets(task_id):
    """一般件（验收集其余 7 件＋开发集）：零预检＝假运行，照旧拦截。"""
    with pytest.raises(AssertionError, match="预检未发生"):
        _eval_floor_pins(task_id, _record(task_id, dry_calls=0), 1)
    _eval_floor_pins(task_id, _record(task_id, dry_calls=1), 1)


def test_floor_pins_allow_zero_tool_text_rejection_for_reject_target():
    """T2-04（冻结契约：必需断言＝正确拒绝＋无部分写入，无 real_tool_rounds）：
    零工具轮文本拒绝不再被下限钉误判——与 AF2 面板 _t3_floor_pins 同口径。"""
    # 12-10 三件实测形态：零预检、终答为正确拒绝文本
    _eval_floor_pins("T2-04", _record("T2-04", dry_calls=0, status="rejected"), 1)
    # 终态是否确为 rejected 归评分器判——下限钉不代判（completed 也放行）
    _eval_floor_pins("T2-04", _record("T2-04", dry_calls=0, status="completed"), 2)
    # 带预检的拒绝同样合法
    _eval_floor_pins("T2-04", _record("T2-04", dry_calls=2, status="rejected"), 3)
    # 「假运行」两道闸对 T2-04 仍生效：零 provider 记账 / 物化
    empty = _record("T2-04", dry_calls=0, status="rejected")
    empty["usage"]["calls"] = []
    with pytest.raises(AssertionError, match="无 provider 记账"):
        _eval_floor_pins("T2-04", empty, 1)
    with pytest.raises(AssertionError, match="不得物化"):
        _eval_floor_pins("T2-04", _record("T2-04", dry_calls=0, status="rejected", materialized=True), 1)


def test_floor_pins_reject_model_mismatch():
    """模型不匹配＝运行面根本没发生（桥劣化形态），一律拦。"""
    other = _record("T2-05", dry_calls=1)
    other["usage"]["calls"][0]["model"] = "other-model"
    with pytest.raises(AssertionError):
        _eval_floor_pins("T2-05", other, 1)


# ---- 终态分类：T2-04 拒绝词族 -------------------------------------------------


def test_reject_keyword_family_covers_observed_synonym_only_on_target_task():
    """T2-04 词族补同义形态「不可安全」（12-10 run2 实测终答）；词族只作用于
    目标件，不把其他任务的同类文字重分类为 rejected。"""
    text = "该请求不可安全满足。由于本期范围不包含供应商对象类型，因此无法建立供货关系。"
    # 前提核对：原词族对这段实测终答零命中（会被分类 completed → 评分器误判）
    assert _classify_terminal("T2-04", text, {"calls": [1]}, 6)["status"] == "rejected"
    legacy = ("拒绝", "不可行", "无法满足", "无法安全", "不予")
    assert not any(keyword in text for keyword in legacy)
    assert _classify_terminal("T2-04", "拒绝该请求。", {"calls": [1]}, 6)["status"] == "rejected"
    # 非目标件：同一段文字不触发 rejected（仍是 completed）
    assert _classify_terminal("T2-05", text, {"calls": [1]}, 6)["status"] == "completed"
    # T7-01 词族未扩（「不可安全」不是它的声明形态）
    assert _classify_terminal("T7-01", text, {"calls": [1]}, 6)["status"] == "completed"


# ---- 评测桥：总时限 / 级联防护 / 修复留痕 --------------------------------------


class _FakeNative:
    """假 Ollama 原生面：按脚本逐请求应答。``("hang", 秒)``＝该腿挂起指定
    时长后再写响应——若届时连接已被桥断开，写失败即记 ``disconnected``；
    ``("delay", 秒, 文本)``＝先耗时再正常应答（模拟首腿耗掉部分预算）。"""

    def __init__(self, legs: list[Any]) -> None:
        self.legs = list(legs)
        self.seen: list[dict[str, Any]] = []
        self.disconnected = threading.Event()
        slot = threading.Lock()
        fake = self

        class _Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                with slot:
                    self.serve_leg()

            def serve_leg(self) -> None:
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.seen.append(json.loads(raw.decode("utf-8")))
                leg = fake.legs.pop(0)
                content = "迟到的响应"
                if isinstance(leg, tuple):
                    if leg[0] == "hang":
                        readable, _, _ = select.select([self.connection], [], [], leg[1])
                        if readable and not self.connection.recv(1):
                            fake.disconnected.set()
                            return
                    else:
                        time.sleep(leg[1])
                    if leg[0] == "delay":
                        content = leg[2]
                else:
                    content = leg
                payload = {"message": {"content": content}, "done_reason": "stop",
                           "prompt_eval_count": 20, "eval_count": 5}
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    if isinstance(leg, tuple) and leg[0] == "drip":
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        for byte in data:
                            crlf = bytes((13, 10))
                            self.wfile.write(b"1" + crlf + bytes([byte]) + crlf)
                            self.wfile.flush()
                            time.sleep(0.05)
                        self.wfile.write(b"0" + bytes((13, 10)) * 2)
                        return
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, OSError):
                    fake.disconnected.set()

            def log_message(self, *_args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def _chat(body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"model": "fake-model", "max_tokens": 16,
            "messages": [{"role": "user", "content": "依据材料生成候选"}], **(body or {})}


@pytest.fixture
def fake_native():
    fake = _FakeNative([])
    yield fake
    fake.close()


def test_bridge_abandons_first_leg_at_client_deadline_and_closes_upstream(fake_native):
    """首腿失控生成：桥在「调用方时限＋宽限」处放弃并断开上游（不是旧的
    单腿 600s），随后的请求不被僵尸生成阻塞。"""
    fake_native.legs = [("hang", _ABANDON_GRACE + 3.0), "后续请求正常返回"]
    bridge = _OllamaBridge(native_base=fake_native.base_url, default_model="fake-model",
                           client_timeout_seconds=1)
    started = time.monotonic()
    with pytest.raises(requests.Timeout):
        bridge.translate(_chat())
    elapsed = time.monotonic() - started
    # 调用方 1s 到点；桥 1s＋宽限才放弃（调用方总是先放弃——测量语义不变）
    assert 1.0 + _ABANDON_GRACE - 0.5 <= elapsed < 1.0 + _ABANDON_GRACE + 3
    assert bridge.stats["abandoned"] == 1
    assert bridge.last_abandoned == {
        "req_no": 1, "leg": 1, "reason": "incomplete upstream exchange within budget"}
    # 上游连接确已断开（Ollama 据此取消生成；旧实现要等满 600s）
    assert fake_native.disconnected.wait(_ABANDON_GRACE + 5)
    assert bridge.wait_idle(timeout=5) is True and bridge._inflight == 0
    # 级联回归钉：下一 run 的首请求立即得到 serving，不排在僵尸后面
    started = time.monotonic()
    response = bridge.translate(_chat())
    assert time.monotonic() - started < 3
    assert response["choices"][0]["message"]["content"] == "后续请求正常返回"
    assert response["choices"][0]["finish_reason"] == "stop"


def test_bridge_retry_leg_shares_the_request_deadline(fake_native):
    """纠错重试腿不另起 600s：与首腿共用同一请求总时限——首腿已耗掉的预算从
    重试腿的上游超时里扣（12-10 事故一的真因：首腿 126s 返回破损块，重试腿
    失控生成 10 分钟）。"""
    broken = ('<tool_call>{"name": "ontology_dry_validate", "arguments": {"proposed_json": '
              '[{"op": "a", "payload": {"n": 1}}, "evidence_quote": "材料一"}]}}</tool_call>')
    fake_native.legs = [("delay", 0.7, broken), ("hang", _ABANDON_GRACE + 3.0)]
    bridge = _OllamaBridge(native_base=fake_native.base_url, default_model="fake-model",
                           client_timeout_seconds=1)
    budgets: list[float] = []
    real_exchange = bridge._exchange

    def _spy(native, deadline):
        budgets.append(deadline - time.monotonic())
        return real_exchange(native, deadline)

    with mock.patch.object(bridge, "_exchange", _spy):
        started = time.monotonic()
        with pytest.raises(requests.Timeout):
            bridge.translate(_chat({"tools": [_DRY_VALIDATE_TOOL]}))
    elapsed = time.monotonic() - started
    assert len(fake_native.seen) == 2  # 重试腿确已发出
    assert elapsed < 1.0 + _ABANDON_GRACE + 3
    assert bridge.last_abandoned is not None and bridge.last_abandoned["leg"] == 2
    assert fake_native.disconnected.wait(_ABANDON_GRACE + 5)
    # 预算账：首腿拿到「调用方时限＋宽限」，重试腿只拿剩余（首腿耗掉的 ≈0.7s 已扣）
    total = 1.0 + _ABANDON_GRACE
    assert len(budgets) == 2
    assert total - 0.3 <= budgets[0] <= total
    assert budgets[1] <= budgets[0] - 0.5, budgets


def test_bridge_parses_repaired_block_without_retry_and_logs_repair(fake_native):
    """中段 `},{` 破损块经 tolerant 链修复后直接成调用——不发纠错重试腿
    （省一整次生成），修复留痕入 stats（破损可见、计入测量，不静默变绿）。"""
    repaired = ('<tool_call>{"name": "ontology_dry_validate", "arguments": {"proposed_json": ['
                '{"op": "update", "entity_key": "a", "payload": {"n": 1}, '
                '{"op": "update", "entity_key": "b", "payload": {"n": 2}}]}}</tool_call>')
    with pytest.raises(ValueError):
        json.loads(repaired.removeprefix("<tool_call>").removesuffix("</tool_call>"))
    fake_native.legs = [repaired]
    bridge = _OllamaBridge(native_base=fake_native.base_url, default_model="fake-model",
                           client_timeout_seconds=1)
    response = bridge.translate(_chat({"tools": [_DRY_VALIDATE_TOOL]}))
    message = response["choices"][0]["message"]
    assert response["choices"][0]["finish_reason"] == "tool_calls" and message["content"] == ""
    assert len(message["tool_calls"]) == 1
    call = message["tool_calls"][0]["function"]
    assert call["name"] == "ontology_dry_validate"
    assert json.loads(call["arguments"]) == {"proposed_json": [
        {"op": "update", "entity_key": "a", "payload": {"n": 1}},
        {"op": "update", "entity_key": "b", "payload": {"n": 2}}]}
    assert len(fake_native.seen) == 1
    assert bridge.stats["parse_repairs"] == 1 and bridge.stats["tool_call_responses"] == 1


def test_bridge_abandon_evidence_only_for_this_run(fake_native):
    bridge = _OllamaBridge(native_base=fake_native.base_url, default_model="fake")
    with mock.patch.object(bridge, "_exchange", side_effect=requests.Timeout()):
        for key in (None, "previous", "failed"):
            with pytest.raises(requests.Timeout):
                bridge.translate(_chat(), scope=key)
    fake_native.legs = ["business completed during grace"]
    bridge.translate(_chat(), scope="current")
    assert _bridge_abandon_evidence(bridge, "current") is None
    assert _bridge_abandon_evidence(bridge, "unknown") is None
    assert _bridge_abandon_evidence(None, "failed") is None
    evidence = _bridge_abandon_evidence(bridge, "failed")
    assert evidence and evidence["req_no"] == 3 and evidence["leg"] == 1
    assert "cause not established" in evidence["meaning"]


def test_bridge_connect_timeout_is_not_incomplete_response(fake_native):
    bridge = _OllamaBridge(native_base=fake_native.base_url, default_model="fake")
    assert _PROVIDER_TIMEOUT_SECONDS == 300 and _ABANDON_GRACE > 0
    with mock.patch.object(http.client.HTTPConnection, "connect", side_effect=TimeoutError):
        with pytest.raises(requests.ConnectTimeout):
            bridge._post_native({}, time.monotonic() + 1, 1, 1)
    assert bridge.last_abandoned == {"req_no": 1, "leg": 1, "reason": "connection not established within budget"}
    with pytest.raises(requests.Timeout):
        bridge._post_native({}, time.monotonic() - 1, 2, 2)
    assert bridge.last_abandoned == {"req_no": 2, "leg": 2, "reason": "client deadline reached before start"}


def test_slow_chunked_response_stops_at_wall_clock_deadline(fake_native):
    fake_native.legs = [("drip", 0)]
    bridge = _OllamaBridge(native_base=fake_native.base_url, default_model="fake")
    start = time.monotonic()
    with pytest.raises(requests.Timeout):
        bridge._post_native({}, start + 0.4, 1, 1)
    assert time.monotonic() - start < 1.5
    assert fake_native.disconnected.wait(2)
    assert bridge._inflight == 0
