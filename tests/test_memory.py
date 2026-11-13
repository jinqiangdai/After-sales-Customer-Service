"""四层记忆测试：L2 档案 / L3 摘要 / L4 语义召回 / 读写四规则 / 级联删除。"""
import pytest

from app.memory.manager import MemoryManager
from app.rules import data_access as da


@pytest.fixture
def mgr():
    m = MemoryManager()
    yield m
    # 清理测试产生的临时用户数据
    m.delete_user("test-u1")
    da.redis_client().delete("session:test-mem-s1")


# ---------------------------------------------------------------- L2 用户档案

def test_L2_种子档案加载(mgr):
    p = mgr.profiles.get("u1001")
    assert p and p["member_level"] == "钻石会员" and p["theme_preference"] == "深色"


def test_L2_更新与双时间历史(mgr):
    mgr.profiles.update("u1001", "theme_preference", "浅色")
    assert mgr.profiles.get("u1001")["theme_preference"] == "浅色"
    events = mgr.profiles.history("u1001")
    assert events and events[-1]["field"] == "theme_preference"
    # 双时间字段必须存在（valid_time 生效时间 / transaction_time 记录时间）
    assert "valid_time" in events[-1] and "transaction_time" in events[-1]
    mgr.profiles.update("u1001", "theme_preference", "深色")  # 还原种子值


def test_L2_写入高价值过滤(mgr):
    """规则 1：schema 外字段（闲聊内容）被拒绝写入。"""
    r = mgr.profiles.update("u1001", "闲聊内容", "今天天气不错")
    assert "error" in r


def test_L2_合并策略不覆盖旧事项(mgr):
    """规则 2：pending_items 合并——新投诉不覆盖未解决的旧投诉。"""
    mgr.profiles.update("u1001", "pending_items", ["新投诉：商品破损"])
    pendings = mgr.profiles.get("u1001")["pending_items"]
    assert any("退货申请" in x for x in pendings)  # 旧事项保留
    assert any("新投诉" in x for x in pendings)     # 新事项并入
    mgr.profiles.update("u1001", "pending_items", ["订单 202610080007 退货申请等待商家审核"])  # 还原


# ---------------------------------------------------------------- L3 近期摘要

def test_L3_摘要链路(mgr):
    """L1→L3 沉淀：会话状态压缩为诉求/待办/结论。"""
    state = {
        "intent": "退换货申请",
        "slots": {},
        "history": [
            {"role": "user", "content": "我想退货"},
            {"role": "assistant", "content": "请提供您的订单号"},
        ],
        "low_conf_streak": 0,
    }
    s = mgr.summaries.save("test-u1", state)
    assert s["诉求"] == "退换货申请"
    assert any("订单号" in x for x in s["待办"])  # 待办是列表，做子串判断
    got = mgr.summaries.get("test-u1")
    assert got and "结论" in got and "请提供您的订单号" in got["结论"]


# ---------------------------------------------------------------- L4 语义记忆

def test_L4_语义召回按用户过滤(mgr):
    hits = mgr.semantic.recall("u1001", "退货退款怎么处理")
    assert hits and all(h["metadata"]["user_id"] == "u1001" for h in hits)
    assert any(h["metadata"]["type"] == "七天无理由退货" for h in hits)


def test_L4_新案例沉淀后可召回(mgr):
    mgr.semantic.add("test-u1", "质量投诉", "台灯", "台灯闪烁", "换新处理，用户满意")
    hits = mgr.semantic.recall("test-u1", "台灯质量问题")
    assert hits and any(h["metadata"]["type"] == "质量投诉" for h in hits)


# ---------------------------------------------------------------- 统一入口与合规

def test_get_context_含档案与提醒(mgr):
    """开场召回：u1001 有未完成事项 → context 含档案 + pending_note 非空。"""
    ctx = mgr.get_context("u1001", "我想退货")
    assert ctx["context"] and "钻石会员" in ctx["context"]
    assert ctx["pending_note"] and "退货申请" in ctx["pending_note"]


def test_summarize_沉淀并清理L1(mgr):
    mgr.sessions.set("test-mem-s1", {
        "intent": "查物流", "slots": {"order_id": "202610200002"},
        "history": [{"role": "user", "content": "到哪了"}, {"role": "assistant", "content": "派送中"}],
        "low_conf_streak": 0,
    })
    s = mgr.summarize("test-mem-s1", "test-u1")
    assert s and s["诉求"] == "查物流"
    assert mgr.sessions.get("test-mem-s1") is None  # L1 已清理


def test_级联删除合规(mgr):
    """规则 4：delete_user 级联清理 L2/L3/L4。"""
    mgr.summaries.save("test-u1", {"intent": "查物流", "slots": {}, "history": [], "low_conf_streak": 0})
    mgr.semantic.add("test-u1", "质量投诉", "台灯", "台灯闪烁", "换新处理")
    mgr.delete_user("test-u1")
    assert mgr.profiles.get("test-u1") is None
    assert mgr.summaries.get("test-u1") is None
    assert not mgr.semantic.recall("test-u1", "台灯")
