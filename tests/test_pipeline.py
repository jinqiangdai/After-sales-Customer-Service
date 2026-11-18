"""⑥ pipeline 端到端测试：三层串联 / 状态管理 / 转人工兜底 / 投诉升级。

工具层路径用 mock LLM（测试策略 C）；规则层与上下文层为真实组件。
"""
import json

import pytest

from app.funnel import tool_layer
from app.funnel.pipeline import FunnelPipeline


@pytest.fixture
def pl():
    p = FunnelPipeline()
    yield p
    # 清理本测试产生的会话状态
    for sid in ["p-t1", "p-t2", "p-t3", "p-t4", "p-t5", "p-t6", "p-t7", "p-t8", "p-t9", "p-t10", "p-t11", "p-t12", "p-t13", "p-t14", "p-t15", "p-t16", "p-t17", "p-t18", "p-t19", "p-t20", "p-t21", "p-t22", "p-t23", "p-t24", "p-t25", "p-t26"]:
        p._sessions.clear(sid)


@pytest.fixture(autouse=True)
def _clean_return_requests():
    """清理 apply_return 写入 Redis 的实时退货申请，避免测试间状态污染。"""
    yield
    from app.rules import data_access as da

    r = da.redis_client()
    for oid in ["202610180003", "202609280006", "202610200001", "202610180004"]:
        r.delete(f"return_request:{oid}")


def test_规则层命中_转人工(pl):
    r = pl.process("p-t1", "我要转人工")
    assert r["intent"] == "转人工" and r["reply"]["type"] == "handoff"
    assert r["trace"]["rule"]["matched"] is True


def test_规则层命中_查物流直接答(pl):
    """规则优先的体现：订单号正则 + 关键词在规则层就完成分派与回复，零 LLM 调用。

    问题 1 修复后回复类型为订单全景（order_overview）：物流 + 订单状态 + 售后合并。
    """
    r = pl.process("p-t2", "订单 202610200002 到哪了")
    assert r["trace"]["rule"]["matched"] is True
    assert r["reply"]["type"] == "order_overview" and "转运中心" in r["reply"]["content"]
    assert "当前订单状态" in r["reply"]["content"]
    assert "tool" not in r["trace"]  # 没走到工具层


def test_规则层命中_参数咨询查表(pl):
    """品类词快查表：洗衣机 → 大家电 → 直接查 WAR-002，同样零 LLM。"""
    r = pl.process("p-t3", "洗衣机保修几年")
    assert r["trace"]["rule"]["matched"] is True
    assert r["reply"]["type"] == "warranty" and "WAR-002" in r["reply"]["content"]


def test_规则层命中_退货资格(pl):
    r = pl.process("p-t4", "订单 202610180003 我要退货")
    assert r["reply"]["type"] == "return_result" and "已受理" in r["reply"]["content"]


def test_上下文层命中路径(pl):
    r = pl.process("p-t5", "我的东西怎么还没动静")
    assert r["trace"]["rule"]["matched"] is False
    assert r["trace"]["context"]["matched"] is True
    assert r["intent"] == "查物流"
    assert "订单号" in r["reply"]["content"]  # 无槽位 → 引导提供订单号


def test_状态机跨轮工作(pl):
    """第一轮退货 → L1 写入意图；第二轮追问运费 → 状态机 SM-001 拦截。"""
    pl.process("p-t6", "我想退货")
    r = pl.process("p-t6", "退货的话运费谁出")
    assert r["trace"]["rule"]["rule_id"] == "SM-001"


def test_连续澄清转人工(monkeypatch, pl):
    clarify = {"content": "请问您的订单号是多少？", "tool_calls": []}
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: clarify)
    # 用歧义句（AMB-001/AMB-003）：穿透规则层与上下文层，真正到达工具层的澄清路径
    r1 = pl.process("p-t7", "它怎么老是出状况")
    assert r1["trace"]["state"]["streak"] == 1 and r1["reply"]["type"] == "text"
    r2 = pl.process("p-t7", "感觉不太对劲")
    assert r2["reply"]["type"] == "handoff" and r2["intent"] == "转人工"
    # 缺陷 3 修复回归：trace 记录最终结果——转人工轮次的依据应为 TOOL-HANDOFF
    assert r2["trace"]["tool"]["rule_id"] == "TOOL-HANDOFF"


def test_工具层路径_mock(monkeypatch, pl):
    monkeypatch.setattr(
        tool_layer.llm,
        "chat_tools",
        lambda *a, **k: {"content": None, "tool_calls": [{"name": "query_warranty", "arguments": json.dumps({"category": "大家电"}, ensure_ascii=False)}]},
    )
    # 用歧义句（AMB-001）：规则层无关键词、上下文层放行，确保真正走到工具层
    r = pl.process("p-t8", "它怎么老是出状况")
    assert r["trace"]["tool"]["matched"] is True
    assert r["reply"]["type"] == "warranty"


def test_投诉升级检查(pl):
    """订单 202610220009 issue.severity=严重 → 转人工 + 自动创建工单（PRD 4.5 条件 4）。"""
    r = pl.process("p-t9", "订单 202610220009 收到就是坏的", user_id="u1002")
    assert r["intent"] == "转人工" and r["reply"]["type"] == "handoff"
    assert "工单已创建" in r["reply"]["content"]


def test_严重度一般的不升级(pl):
    """订单 202610100005 issue.severity=一般 → 走正常质量投诉路径，不升级。"""
    r = pl.process("p-t9", "订单 202610100005 收到是坏的")
    assert r["intent"] == "质量投诉" and r["reply"]["type"] == "text"


def test_槽位填充后完成退货(pl):
    """修复验证：客服要订单号 → 用户回复纯订单号 → 直接出退货结论，不再问第二遍。"""
    r1 = pl.process("p-t10", "我想退货")
    assert "订单号" in r1["reply"]["content"]  # 第一次要订单号（合理）
    r2 = pl.process("p-t10", "202610180003")
    assert r2["trace"]["rule"]["rule_id"] == "SM-SLOT"
    assert r2["reply"]["type"] == "return_result" and "已受理" in r2["reply"]["content"]


def test_审核时效追问端到端(pl):
    """修复验证：退货流程中问"什么时候审核" → 秒答 24 小时（全局规则 SM-REVIEW）。"""
    pl.process("p-t11", "订单 202610180003 我要退货")
    r = pl.process("p-t11", "什么时候审核")
    assert r["trace"]["rule"]["rule_id"] == "SM-REVIEW"
    assert "24 小时" in r["reply"]["content"]


def test_查状态全景_含售后进度(pl):
    """问题 1 修复验证：问状态一次答全——订单状态 + 无在途物流 + 退货申请进度。"""
    r = pl.process("p-t14", "订单 202610080007 到哪了")
    assert r["reply"]["type"] == "order_overview"
    content = r["reply"]["content"]
    assert "退货中" in content and "等待商家审核" in content and "暂无在途物流轨迹" in content


def test_全局审核时效_无申请订单(pl):
    """问题 2 修复验证：问审核时效但订单无退货申请 → 如实说明，不答非所问。"""
    r = pl.process("p-t15", "订单 202610180004 什么时候审核")
    assert r["trace"]["rule"]["rule_id"] == "SM-REVIEW"
    assert "尚未提交退货申请" in r["reply"]["content"]


def test_转人工即执行(pl):
    """问题 3 修复验证：明确要求转人工 → 直接给转接进度 + 工单，不再重复抱歉话术。"""
    r = pl.process("p-t16", "我要转人工", user_id="u1002")
    assert r["reply"]["type"] == "handoff"
    assert "已为您转接人工客服" in r["reply"]["content"]
    assert "工单" in r["reply"]["content"]
    assert "抱歉" not in r["reply"]["content"]


def test_查询保修政策不再判查物流(monkeypatch, pl):
    """共现冲突回归（用户实测发现）+ RAG 兜底：查询+保修政策 → 参数咨询，
    规则层确定性答不了 → 走 RAG 检索（mock LLM 生成），不再索要订单号查物流。

    断言的是"不再出现索要订单号的话术"——政策片段本身合法提到"订单号"
    （如报修方式）不属于缺陷。
    """
    monkeypatch.setattr(tool_layer.llm, "chat", lambda *a, **k: "根据平台政策，各品类整机保修期一般为 12 个月。")
    monkeypatch.setattr(tool_layer.llm, "chat_tools", lambda *a, **k: {"content": "请问您想了解哪个品类的保修政策？", "tool_calls": []})
    r = pl.process("p-t17", "我要查询一下保修政策")
    assert r["trace"]["rule"]["rule_id"] == "INT-005"
    assert "请提供您的订单号" not in r["reply"]["content"]
    assert "保修" in r["reply"]["content"]


def test_RAG_参数咨询细节检索(monkeypatch, pl):
    """RAG 兜底回归：无品类词的参数咨询（配件细则）→ 规则答不了 → RAG 命中生成。"""
    monkeypatch.setattr(tool_layer.llm, "chat", lambda *a, **k: "随机附赠配件随主机保修，单独购买配件保修 3 个月。")
    r = pl.process("p-t24", "配件保修多久")
    assert r["trace"]["rule"]["rule_id"] == "INT-005"
    assert r["trace"].get("rag", {}).get("matched") is True
    assert "保修" in r["reply"]["content"]


def test_闲聊不触发转人工(pl):
    """缺陷 1 修复回归：连续确认/寒暄不触发自动转人工（用户实测"好的→好→好"被转人工）。"""
    r1 = pl.process("p-t25", "好的")
    r2 = pl.process("p-t25", "好")
    assert r1["trace"]["rule"]["rule_id"] == "RULE-CHAT"
    assert r2["trace"]["rule"]["rule_id"] == "RULE-CHAT"
    assert r1["reply"]["type"] != "handoff" and r2["reply"]["type"] != "handoff"


def test_转人工幂等_复用同一工单(pl):
    """缺陷 2 修复回归：同会话两次转人工 → 复用同一工单号，不重复创建。"""
    import re as _re

    r1 = pl.process("p-t26", "我要转人工", user_id="u1002")
    t1 = _re.search(r"WO-\d{8}-\d{3}", r1["reply"]["content"]).group(0)
    r2 = pl.process("p-t26", "我要转人工", user_id="u1002")
    t2 = _re.search(r"WO-\d{8}-\d{3}", r2["reply"]["content"]).group(0)
    assert t1 == t2


def test_首轮注入记忆开场提醒(pl):
    """记忆活演示：u1001 有未完成事项 → 首轮回复带提醒，次轮不带。"""
    r1 = pl.process("p-t18", "我的订单到哪了", user_id="u1001")
    assert "提醒" in r1["reply"]["content"] and "退货申请" in r1["reply"]["content"]
    r2 = pl.process("p-t18", "谢谢")
    assert "提醒" not in r2["reply"]["content"]


def test_首轮提醒预填订单号(pl):
    """明知故问修复：提醒里点名了订单号 → 预填槽位直接服务，不再要单号。

    u1001 首轮问物流 → 系统直接用 pending 订单 202610080007 答全景，
    回复含"提醒"与订单全景，但不含"请提供您的订单号"。
    """
    r = pl.process("p-t19", "我的订单到哪了", user_id="u1001")
    assert "提醒" in r["reply"]["content"]
    assert "202610080007" in r["reply"]["content"]
    assert "请提供您的订单号" not in r["reply"]["content"]


def test_纯符号_确定性追问(pl):
    """符号清洗 + 纯符号兜底：只回澄清话术、零 LLM（trace 无 tool 层）。"""
    r = pl.process("p-t20", "（（（")
    assert r["trace"]["rule"]["rule_id"] == "RULE-EMPTY"
    assert "没太理解" in r["reply"]["content"]
    assert "tool" not in r["trace"]


def test_带符号_清洗后正常匹配(pl):
    """符号清洗不破坏正常意图：『（退货）』清洗为『退货』→ 正常命中退换货。"""
    r = pl.process("p-t21", "（退货）")
    assert r["trace"]["rule"]["rule_id"] == "INT-003"


def test_连续纯符号两次转人工(pl):
    """纯符号追问计入 streak：连续两次 → 条件 1 转人工。"""
    r1 = pl.process("p-t22", "。。。")
    assert r1["trace"]["rule"]["rule_id"] == "RULE-EMPTY"
    r2 = pl.process("p-t22", "。。。")
    assert r2["reply"]["type"] == "handoff"


def test_转人工门槛_LLM单轮判断被降级(monkeypatch, pl):
    """防御纵深回归（用户实测）：LLM 对碎片调用 request_human → 降级为澄清，
    不直接转人工；连续第二次才由 streak 转人工。"""
    from app.funnel import tool_layer

    monkeypatch.setattr(
        tool_layer.llm,
        "chat_tools",
        lambda *a, **k: {"content": None, "tool_calls": [{"name": "request_human", "arguments": json.dumps({"reason": "无法判断用户意图"}, ensure_ascii=False)}]},
    )
    r1 = pl.process("p-t23", "（没有")
    assert r1["reply"]["type"] == "text" and "没太理解" in r1["reply"]["content"]
    r2 = pl.process("p-t23", "（没有")
    assert r2["reply"]["type"] == "handoff"  # streak 达标才转人工


def test_带前缀订单号端到端(pl):
    """修复验证：客服要订单号 → 用户回"订单号是 xxx" → 直接出退货结论。"""
    pl.process("p-t12", "我想退货")
    r = pl.process("p-t12", "订单号是 202610180003")
    assert r["trace"]["rule"]["rule_id"] == "SM-SLOT"
    assert r["reply"]["type"] == "return_result" and "已受理" in r["reply"]["content"]


def test_开局报订单号_查详情并引导(pl):
    """修复验证：无上下文直接报订单号 → 返回订单详情 + 引导下一步，不追问。"""
    r = pl.process("p-t13", "202610180003")
    assert r["trace"]["rule"]["rule_id"] == "SM-SLOT"
    assert r["reply"]["type"] == "order" and "轻便运动鞋" in r["reply"]["content"]
    assert "请问您想" in r["reply"]["content"]


def test_开局报单号_退货中订单引导审核(pl):
    """根因 1 修复验证：退货中的订单不再机械引导"查询物流、申请退货"。"""
    r = pl.process("p-t14", "202610080007")
    assert "审核进度" in r["reply"]["content"]
    assert "请问您想查询物流" not in r["reply"]["content"]


def test_退货中订单再提退货_不重复申请(pl):
    """根因 3 修复验证：订单已在退货流程中 → 提示无需重复申请，不再二次受理。"""
    r = pl.process("p-t15", "订单 202610080007 我要退货")
    assert "无需重复申请" in r["reply"]["content"]


def test_历史槽位_反问不再要订单号(pl):
    """根因 2 修复验证：反问句没提订单号 → 用历史槽位作答，不再要单号。"""
    pl.process("p-t16", "订单 202610080007 到哪了")
    r = pl.process("p-t16", "我都退货中了还查询什么物流")
    assert "订单号" not in r["reply"]["content"]
    assert "无需重复申请" in r["reply"]["content"]
