"""C-2 上下文层单元测试：语义匹配 / 置信度 / 放行 / 日志 / 与规则层互补。"""
import json
import pathlib

from app.funnel.context_layer import LOG_FILE, ContextLayer
from app.rules.rule_matcher import RuleMatcher

layer = ContextLayer()
matcher = RuleMatcher()


def test_常规表达_查物流():
    r = layer.process("s-c2-1", "我的东西怎么还没动静")
    assert r["matched"] and r["intent"] == "查物流"


def test_常规表达_退换货():
    r = layer.process("s-c2-2", "穿着不合适，想把它寄回去")
    assert r["matched"] and r["intent"] == "退换货申请"


def test_常规表达_质量投诉():
    r = layer.process("s-c2-3", "这个东西做工太差了")
    assert r["matched"] and r["intent"] == "质量投诉"


def test_常规表达_参数咨询():
    r = layer.process("s-c2-4", "它支持哪些功能")
    assert r["matched"] and r["intent"] == "商品参数咨询"


def test_无关消息放行到工具层():
    """与任何意图都不相似的闲聊 → 不命中，放行 C-3。"""
    r = layer.process("s-c2-5", "今天晚饭吃什么好呢")
    assert not r["matched"] and r["layer"] == "context"


def test_日志写入():
    layer.process("s-c2-6", "我的东西怎么还没动静")
    lines = LOG_FILE.read_text(encoding="utf-8").strip().splitlines()
    last = json.loads(lines[-1])
    assert last["human_label"] is None and "predict_intent" in last


def test_示例库与规则层互补():
    """守护设计约定：示例库专收规则层漏掉的表达，不得被规则层抢先命中。

    若本测试失败，说明某条例句与规则关键词重叠——它永远不会走到 C2b，
    应从示例库移除（或调整规则层关键词）。
    """
    examples = json.loads(pathlib.Path("data/intent_examples.json").read_text(encoding="utf-8"))
    for e in examples["examples"]:
        assert matcher.match(e["text"]) is None, f"示例 {e['id']} 被规则层命中，违反互补原则：{e['text']}"
