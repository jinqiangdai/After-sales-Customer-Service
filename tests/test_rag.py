"""RAG 检索与索引测试（技术选型第 4 节落地）。"""
from app.rag.policy_index import PolicyIndex, split_by_heading
from app.rag.retriever import Retriever


def test_切分_按标题():
    md = "## 处理时效\n退货申请审核：24 小时内。\n## 用户义务\n如实描述问题。"
    chunks = split_by_heading(md)
    assert len(chunks) == 2
    assert chunks[0]["heading"] == "处理时效" and "24 小时" in chunks[0]["content"]


def test_切分_引言归概述():
    md = "# 平台售后服务总则\n\n这里是引言。\n## 服务时间\n每日 9:00-21:00。"
    chunks = split_by_heading(md)
    assert chunks[0]["heading"] == "概述" and "引言" in chunks[0]["content"]


def test_索引构建():
    idx = PolicyIndex()
    assert idx.count > 0  # 11 篇文档切分出几十个块


def test_检索_配件保修细则():
    """规则表覆盖不到的细则（配件保修 3 个月）应能检索到。"""
    r = Retriever()
    hits = r.retrieve("充电器这种配件有保修吗")
    assert hits and hits[0]["similarity"] >= 0.5
    assert any("配件" in h["content"] for h in hits)


def test_检索_退款时效():
    r = Retriever()
    hits = r.retrieve("退款多久能到账")
    assert hits and any("工作日" in h["content"] for h in hits)


def test_检索_来源可追溯():
    r = Retriever()
    hits = r.retrieve("七天无理由退货需要什么条件")
    assert hits and all(h["doc"] and h["heading"] for h in hits)


def test_检索_无关问题无命中():
    """低于阈值 0.5 的无关问题 → 不返回任何片段（转人工条件 2 的判定依据）。"""
    r = Retriever()
    hits = r.retrieve("今天天气怎么样")
    assert not hits
