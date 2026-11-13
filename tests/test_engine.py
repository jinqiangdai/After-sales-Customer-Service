"""业务规则引擎测试：退换货判定链全分支 + 运费险判定（PRD 4.3）。"""
from datetime import date

import pytest

from app.rules import data_access as da
from app.rules.engine import FreightEngine, ReturnEngine


class FixedDate(date):
    """固定日期（2026-10-29）：让时间窗口测试与真实时钟解耦，避免演示数据过期误报。"""

    @classmethod
    def today(cls):
        return cls(2026, 11, 15)


@pytest.fixture(autouse=True)
def _clean_return_requests():
    """清理引擎受理时写入 Redis 的实时退货申请，避免测试间状态污染。"""
    yield
    r = da.redis_client()
    for oid in ["202610180003", "202609280006", "202610210010", "202610080007"]:
        r.delete(f"return_request:{oid}")


# ---------------------------------------------------------------- 判定链分支

def test_判定链_订单不存在():
    r = ReturnEngine().evaluate("000000000000", "七天无理由")
    assert r["decision"] == "error" and "未找到" in r["error"]


def test_判定链_未签收():
    r = ReturnEngine().evaluate("202610200001", "七天无理由")
    assert r["decision"] == "error" and "未签收" in r["error"]


def test_判定链_品类排除(monkeypatch):
    """内衣品类（RET-001 excluded）→ 拒绝：修复"规则表写了但代码没执行"的漏洞。"""
    monkeypatch.setattr(da, "date", FixedDate)
    r = ReturnEngine().evaluate("202610210010", "七天无理由")
    assert r["decision"] == "rejected" and r["reject_type"] == "excluded"
    assert r["rule_id"] == "RET-001" and "卫生安全" in r["reason"]


def test_判定链_重复申请():
    """订单已有进行中退货申请（种子数据 202610080007）→ RET-005 拒绝。"""
    r = ReturnEngine().evaluate("202610080007", "七天无理由")
    assert r["decision"] == "rejected" and r["reject_type"] == "duplicate"
    assert r["rule_id"] == "RET-005"


def test_判定链_窗口内受理(monkeypatch):
    """签收第 4 天（202610180003）→ 受理，运费险走 FRE-001（含险+无理由）。"""
    monkeypatch.setattr(da, "date", FixedDate)
    r = ReturnEngine().evaluate("202610180003", "七天无理由")
    assert r["decision"] == "approved" and r["rule_id"] == "RET-001" and r["signed_day"] == 4
    assert r["freight"]["rule_id"] == "FRE-001"


def test_判定链_质量窗口内受理(monkeypatch):
    """签收第 4 天质量问题 → 走 RET-002（15 天质量窗口），运费商家承担 FRE-002。"""
    monkeypatch.setattr(da, "date", FixedDate)
    r = ReturnEngine().evaluate("202610180003", "质量问题")
    assert r["decision"] == "approved" and r["rule_id"] == "RET-002" and r["window_days"] == 15
    assert r["freight"]["rule_id"] == "FRE-002"


def test_判定链_超无理由窗口拒绝(monkeypatch):
    """签收第 21 天无理由 → RET-001 拒绝 + 建议质量窗口。"""
    monkeypatch.setattr(da, "date", FixedDate)
    r = ReturnEngine().evaluate("202609280006", "七天无理由")
    assert r["decision"] == "rejected" and r["rule_id"] == "RET-001"
    assert "质量问题" in r["suggestion"]


def test_判定链_质量超15天转保修(monkeypatch):
    """签收第 21 天质量问题 → RET-003 拒绝 + 转保修建议。"""
    monkeypatch.setattr(da, "date", FixedDate)
    r = ReturnEngine().evaluate("202609280006", "质量问题")
    assert r["decision"] == "rejected" and r["rule_id"] == "RET-003"
    assert "保修" in r["suggestion"]


# ---------------------------------------------------------------- 运费险判定

def test_运费险_含险无理由(monkeypatch):
    monkeypatch.setattr(da, "date", FixedDate)
    r = FreightEngine().evaluate("202610180003", "七天无理由")
    assert r["rule_id"] == "FRE-001" and "12 元" in r["content"]


def test_运费险_质量商家承担(monkeypatch):
    monkeypatch.setattr(da, "date", FixedDate)
    r = FreightEngine().evaluate("202610180003", "质量问题")
    assert r["rule_id"] == "FRE-002"


def test_运费险_不含险自理(monkeypatch):
    monkeypatch.setattr(da, "date", FixedDate)
    r = FreightEngine().evaluate("202610180004", "七天无理由")
    assert r["rule_id"] == "FRE-003"


# ---------------------------------------------------------------- 数据一致性

def test_受理后实时记录可查():
    """受理后 Redis 记录立即可查（种子 + 实时合并的数据一致性）。

    注意：本用例用真实日期（订单 202610180003 签收 10-25，窗口内状态
    会随日期推移失效），演示数据定期刷新时需同步维护。
    """
    r = ReturnEngine().evaluate("202610180003", "七天无理由")
    assert r["decision"] == "approved"
    rr = da.live_return_request("202610180003")
    assert rr and rr["state"] == "待商家审核"
