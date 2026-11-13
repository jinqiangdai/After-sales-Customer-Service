"""C-3 工具层测试（测试策略 C：mock LLM + 真实数据执行函数）。

分两部分：
1. 工具执行函数真测——用真实模拟数据验证业务行为（不调 LLM）；
2. tool_layer 分派逻辑 mock 测——mock LLM 的 chat_tools 返回，验证
   工具调用 → 模板组装 / 澄清追问 / 转人工兜底 三条路径。

真实 Function Calling 连通性由 scripts/smoke_tool_layer.py 手动验证（策略 B）。
"""
import json
from datetime import date

import pytest

from app.funnel import tool_layer
from app.funnel.tool_layer import ToolLayer
from app.rules import data_access as da
from app.tools import executors as ex


# ---------------------------------------------------------------- 执行函数真测

def test_query_logistics_在途订单():
    r = ex.query_logistics(order_id="202610200002")
    assert r["order_id"] == "202610200002" and len(r["nodes"]) == 3
    assert "expected_delivery" in r


def test_query_logistics_仅运单号反查():
    r = ex.query_logistics(tracking_no="SF12345678901")
    assert r["order_id"] == "202610200001"


def test_query_order_详情():
    r = ex.query_order("202610180003")
    assert r["product"]["category"] == "鞋帽" and r["status"] == "已签收"
    assert len(r["status_timeline"]) == 3  # 双时间状态轨迹


def test_query_order_不存在():
    assert "error" in ex.query_order("000000000000")


def test_query_warranty_命中():
    r = ex.query_warranty("大家电")
    assert r["rule_id"] == "WAR-002" and r["whole_unit_months"] == 12


def test_query_warranty_未知品类():
    r = ex.query_warranty("食品")
    assert "error" in r and "可选品类" in r["error"]


class FixedDate(date):
    """固定日期（2026-10-29）：让时间窗口测试与真实时钟解耦，避免演示数据过期导致误报。"""

    @classmethod
    def today(cls):
        return cls(2026, 11, 15)


def test_apply_return_窗口内通过(monkeypatch):
    monkeypatch.setattr(da, "date", FixedDate)
    # 订单 202610180003：签收 10-25，次日 10-26 起算 → 10-29 为第 4 天，在 7 天窗口内
    r = ex.apply_return("202610180003", "七天无理由")
    assert r["decision"] == "approved" and r["rule_id"] == "RET-001" and r["signed_day"] == 4


def test_apply_return_超窗拒绝(monkeypatch):
    monkeypatch.setattr(da, "date", FixedDate)
    # 订单 202609280006：签收 10-08，次日 10-09 起算 → 10-29 为第 21 天，超 7 天窗口
    r = ex.apply_return("202609280006", "七天无理由")
    assert r["decision"] == "rejected" and r["rule_id"] == "RET-001"
    assert "质量问题" in r["suggestion"]  # 拒绝时给出升级建议


def test_apply_return_质量超15天转保修(monkeypatch):
    monkeypatch.setattr(da, "date", FixedDate)
    r = ex.apply_return("202609280006", "质量问题")
    # 21 天同样超 15 天质量窗口 → RET-003 转保修（引擎完整版后的规则）
    assert r["decision"] == "rejected" and r["rule_id"] == "RET-003"


def test_apply_return_未签收():
    assert "尚未签收" in ex.apply_return("202610200001", "七天无理由")["error"]


def test_create_ticket_生成工单号():
    r = ex.create_ticket("u1002", "质量投诉", "平板到货屏幕碎裂", "202610220009")
    assert r["ticket_id"].startswith("WO-") and r["state"] == "待处理"


def test_request_human():
    r = ex.request_human("用户情绪激烈")
    assert r["handoff"] is True


def test_query_return_progress_有申请():
    """问题 2 修复方案 B：审核时效作为可查数据暴露（订单 202610080007 种子申请）。"""
    r = ex.query_return_progress("202610080007")
    assert r["has_request"] is True and r["audit_hours"] == 24
    assert r["state"] == "等待商家审核"


def test_query_return_progress_无申请():
    r = ex.query_return_progress("202610180004")
    assert r["has_request"] is False


@pytest.fixture(autouse=True)
def _clean_return_requests():
    """清理 apply_return 写入 Redis 的实时退货申请，避免测试间状态污染。"""
    yield
    r = da.redis_client()
    for oid in ["202610180003", "202609280006", "202610200001", "202610180004"]:
        r.delete(f"return_request:{oid}")


# ---------------------------------------------------------------- tool_layer 分派（mock LLM）

@pytest.fixture
def layer():
    return ToolLayer()


def _mock_tool_call(name: str, arguments: dict):
    """构造 mock 的 LLM 返回：带一个工具调用。"""
    return {"content": None, "tool_calls": [{"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)}]}


def test_分派_查保修工具(monkeypatch, layer):
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: _mock_tool_call("query_warranty", {"category": "大家电"}))
    r = layer.process("s-t1", "洗衣机保修几年")
    assert r["intent"] == "商品参数咨询" and r["rule_id"] == "TOOL-query_warranty"
    assert r["reply"]["type"] == "warranty" and "WAR-002" in r["reply"]["content"]


def test_分派_澄清追问(monkeypatch, layer):
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: {"content": "请问您的订单号是多少？", "tool_calls": []})
    r = layer.process("s-t2", "帮我查一下物流")
    assert r["rule_id"] == "TOOL-CLARIFY" and "订单号" in r["reply"]["content"]


def test_分派_转人工工具(monkeypatch, layer):
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: _mock_tool_call("request_human", {"reason": "用户要求"}))
    r = layer.process("s-t3", "我要找人工")
    assert r["intent"] == "转人工" and r["reply"]["type"] == "handoff"


def test_兜底_LLM异常转人工(monkeypatch, layer):
    def boom(*a, **k):
        raise RuntimeError("API 超时")

    monkeypatch.setattr(tool_layer.llm, "chat_tools", boom)
    r = layer.process("s-t4", "随便问点什么")
    assert r["intent"] == "转人工" and r["rule_id"] == "TOOL-HANDOFF"
    assert r["trace"]["handoff_reason"] == "LLM 调用异常"


def test_兜底_参数解析失败转人工(monkeypatch, layer):
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: {"content": None, "tool_calls": [{"name": "apply_return", "arguments": "不是JSON"}]})
    r = layer.process("s-t5", "我要退货")
    assert r["rule_id"] == "TOOL-HANDOFF"


def test_工具业务失败_原样告知(monkeypatch, layer):
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: _mock_tool_call("query_warranty", {"category": "食品"}))
    r = layer.process("s-t6", "食品有保修吗")
    assert "可选品类" in r["reply"]["content"]  # 业务失败信息透传给用户，不硬答
