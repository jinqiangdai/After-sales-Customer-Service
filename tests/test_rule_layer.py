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


def test_状态机_槽位填充纯订单号():
    """A1：会话有意图、缺订单号，用户回复纯订单号 → 填槽继续原意图（不再问第二遍）。"""
    layer._sessions.set("s-test-12", {"intent": "退换货申请", "slots": {}})
    r = layer.process("s-test-12", "202610180003")
    assert r["matched"] and r["rule_id"] == "SM-SLOT"
    assert r["slots"].get("order_id") == "202610180003"
    layer._sessions.clear("s-test-12")


def test_状态机_审核时效追问():
    """全局审核时效规则（SM-REVIEW）：有进行中退货申请 → 从 RET-004 取数答 24 小时。

    用订单 202610080007（orders.json 种子自带"等待商家审核"的申请，确定性好）。
    """
    layer._sessions.set("s-test-13", {"intent": "退换货申请", "slots": {"order_id": "202610080007"}})
    r = layer.process("s-test-13", "什么时候审核")
    assert r["rule_id"] == "SM-REVIEW" and "24 小时" in r["reply"]["content"]
    layer._sessions.clear("s-test-13")


def test_全局审核时效_无订单号():
    """全局审核时效规则：没有订单号可查时 → 先要单号（必然针对某笔订单）。"""
    r = layer.process("s-test-20", "什么时候能审核")
    assert r["rule_id"] == "SM-REVIEW" and "订单号" in r["reply"]["content"]


def test_共现冲突_弱词不抢强词():
    """方向 B 回归（用户实测发现）：『查询』（弱词·查物流）与『保修政策』
    （强词·参数咨询）同现 → 强词胜出，判参数咨询。"""
    r = layer.process("s-test-21", "我要查询一下保修政策")
    assert r["rule_id"] == "INT-005"


def test_共现冲突_查询加物流():
    """同一弱词『查询』与强词『物流』同现 → 强词胜出，判查物流。"""
    r = layer.process("s-test-22", "帮我查一下物流")
    assert r["rule_id"] == "INT-002"


def test_仅弱词命中仍可匹配():
    """只有弱词命中时（无任何强词）→ 弱词兜底，仍可匹配。"""
    r = layer.process("s-test-23", "帮我查一下")
    assert r["rule_id"] == "INT-002"


def test_全局追问_非退货会话也答时效():
    """用户场景回归：会话意图是查物流时问'退款多久能到账' → 直接答时效，
    不再被'退款'强词抢判成新的退货申请。"""
    layer._sessions.set("s-test-24", {"intent": "查物流", "slots": {"order_id": "202610080007"}})
    r = layer.process("s-test-24", "退款多久能到账")
    assert r["rule_id"] == "SM-004" and "1-3 个工作日" in r["reply"]["content"]
    layer._sessions.clear("s-test-24")


def test_全局追问_只读不污染意图():
    """用户补充 2：时效追问命中返回 intent=None，不修改会话意图。"""
    layer._sessions.set("s-test-25", {"intent": "查物流", "slots": {"order_id": "202610080007"}})
    r = layer.process("s-test-25", "退款多久能到账")
    assert r["intent"] is None
    assert layer._sessions.get("s-test-25")["intent"] == "查物流"  # 会话意图未被改写
    layer._sessions.clear("s-test-25")


def test_闲聊快路径_确认词():
    """缺陷 1 修复回归：确认/寒暄词走 RULE-CHAT，不参与 streak。"""
    r = layer.process("s-test-27", "好的")
    assert r["rule_id"] == "RULE-CHAT" and "帮您" in r["reply"]["content"]
    assert r["intent"] is None  # 不污染会话意图


def test_闲聊快路径_拼音碎片():
    """缺陷 1 修复回归：拼音输入（hao）是纯字母碎片 → RULE-CHAT。"""
    r = layer.process("s-test-28", "hao")
    assert r["rule_id"] == "RULE-CHAT"


def test_全局追问_多订单候选询问():
    """用户补充 3：消息无单号且候选（档案未完成事项）多条 → 主动询问哪一笔。"""
    from app.memory.profile_store import ProfileStore

    store = ProfileStore()
    store.update("u1001", "pending_items", [
        "订单 202610080007 退货申请等待商家审核",
        "订单 202610180004 换货处理中",
    ])
    r = layer.process("s-test-26", "退款多久能到账", user_id="u1001")
    assert "哪一笔" in r["reply"]["content"]
    assert "202610080007" in r["reply"]["content"] and "202610180004" in r["reply"]["content"]
    # 还原种子档案（pending_items 是 merge 策略，需删除重建）
    store.delete("u1001")
    ProfileStore()  # 重建触发 seed


def test_状态机_寄回时限追问():
    """全局时效追问（review 类前置条件）：订单有进行中退货申请 → 答 7 天寄回时限。"""
    layer._sessions.set("s-test-14", {"intent": "退换货申请", "slots": {"order_id": "202610080007"}})
    r = layer.process("s-test-14", "怎么寄回")
    assert r["rule_id"] == "SM-003" and "7 天" in r["reply"]["content"]
    layer._sessions.clear("s-test-14")


def test_状态机_退款到账追问():
    layer._sessions.set("s-test-15", {"intent": "退换货申请", "slots": {"order_id": "202610080007"}})
    r = layer.process("s-test-15", "退款什么时候到账")
    assert r["rule_id"] == "SM-004" and "1-3 个工作日" in r["reply"]["content"]
    layer._sessions.clear("s-test-15")


def test_状态机_运费追问有订单号():
    """SM-001 增强：有订单号时按订单运费险标志答 FRE-001/FRE-003，不再要订单号。"""
    layer._sessions.set("s-test-16", {"intent": "退换货申请", "slots": {"order_id": "202610180003"}})
    r = layer.process("s-test-16", "运费谁出")
    assert r["rule_id"] == "SM-001" and "FRE-001" in r["reply"]["content"]
    layer._sessions.clear("s-test-16")


def test_状态机_带前缀的订单号填充():
    """回归：用户回复"订单号是 202610180003"这类带前缀的格式也要接住（不只纯数字）。"""
    layer._sessions.set("s-test-17", {"intent": "退换货申请", "slots": {}})
    r = layer.process("s-test-17", "订单号是 202610180003")
    assert r["rule_id"] == "SM-SLOT" and r["slots"].get("order_id") == "202610180003"
    layer._sessions.clear("s-test-17")


def test_状态机_新订单号覆盖旧槽位():
    """回归：流程中用户改报另一个订单号 → 覆盖旧槽位继续流程。"""
    layer._sessions.set("s-test-18", {"intent": "退换货申请", "slots": {"order_id": "202610180003"}})
    r = layer.process("s-test-18", "202610200002")
    assert r["rule_id"] == "SM-SLOT" and r["slots"].get("order_id") == "202610200002"
    layer._sessions.clear("s-test-18")


def test_无会话意图纯订单号():
    """回归：开局直接报订单号 → SM-SLOT + intent=None（由 pipeline 查订单详情并引导）。"""
    r = layer.process("s-test-19", "202610180003")
    assert r["rule_id"] == "SM-SLOT" and r["intent"] is None
