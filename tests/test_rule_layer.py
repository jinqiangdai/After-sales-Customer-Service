"""C-1 规则层单元测试：关键词 / 正则 / 否定词 / 优先级 / 状态机。"""
from app.funnel.rule_layer import RuleLayer

layer = RuleLayer()


def test_转人工():
    r = layer.process("s-test-1", "我要转人工")
    assert r["matched"] and r["rule_id"] == "INT-001"


def test_查物流():
    r = layer.process("s-test-2", "我的订单到哪了")
    assert r["matched"] and r["intent"] == "查物流"


def test_退换货():
    r = layer.process("s-test-3", "我想退货")
    assert r["matched"] and r["rule_id"] == "INT-003"


def test_质量投诉():
    r = layer.process("s-test-4", "收到的东西是坏的")
    assert r["matched"] and r["intent"] == "质量投诉"


def test_参数咨询():
    r = layer.process("s-test-5", "洗衣机保修几年")
    assert r["matched"] and r["intent"] == "商品参数咨询"


def test_否定词排除():
    r = layer.process("s-test-6", "我不是要退货，随便问问")
    assert not r["matched"]


def test_订单号槽位提取():
    r = layer.process("s-test-7", "订单 202610200001 到哪了")
    assert r["matched"] and r["slots"].get("order_id") == "202610200001"


def test_运单号槽位提取():
    r = layer.process("s-test-8", "帮我查 SF12345678901")
    assert r["matched"] and r["slots"].get("tracking_no") == "SF12345678901"


def test_转人工优先级最高():
    r = layer.process("s-test-9", "我要退货，不行就转人工")
    assert r["rule_id"] == "INT-001"


def test_状态机确定性推进():
    layer._sessions.set("s-test-10", {"intent": "退换货申请", "slots": {"order_id": "202610180003"}})
    r = layer.process("s-test-10", "退货的话运费谁出")
    assert r["matched"] and r["rule_id"] == "SM-001"
    layer._sessions.clear("s-test-10")


def test_未命中放行到上下文层():
    r = layer.process("s-test-11", "今天天气不错")
    assert not r["matched"]
