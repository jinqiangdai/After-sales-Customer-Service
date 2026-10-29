"""工具执行函数：C-3 工具层调用的 6 个工具的后端实现。

数据来源（模拟真实接口的形态，技术选型「模拟数据」决策）：
- 订单 / 物流 / 规则表 → data/ 下的 JSON 文件（模拟订单系统 / 物流接口 / 规则库）；
- 工单 → Redis（Memurai 提供服务），工单号用 Redis INCR 计数器生成。

约定：所有执行函数返回 dict；失败时返回 {"error": "原因"}，
成功时返回业务数据，由 tool_layer 的模板组装成结构化回复。
"""
import json
import pathlib
import time
from datetime import date, datetime

import redis

from app.config import settings

DATA_DIR = pathlib.Path(__file__).resolve().parents[2] / "data"


def _load(name: str):
    """加载 data/ 下的 JSON 数据文件。"""
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def _redis() -> redis.Redis:
    """工具层的 Redis 连接（工单存储），与记忆模块共用同一个 Memurai 服务。"""
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)


def _find_order(order_id: str) -> dict | None:
    """按订单号查订单，不存在返回 None。"""
    for o in _load("orders.json"):
        if o["order_id"] == order_id:
            return o
    return None


def _live_return_request(order_id: str) -> dict | None:
    """读取 Redis 中的实时退货申请（apply_return 受理时写入），无则返回 None。

    订单文件（orders.json）里的 return_request 是种子数据；实时受理的申请
    写入 Redis。查询时必须两者合并——否则"刚受理的申请"在查询时看不到。
    """
    r = _redis()
    return r.hgetall(f"return_request:{order_id}") or None


# ---------------------------------------------------------------- 查物流

def query_logistics(order_id: str = None, tracking_no: str = None) -> dict:
    """查询物流轨迹与当前状态。

    优先按 order_id 找到订单，再从 logistics.json 取轨迹；
    仅凭 tracking_no 时反查运单。轨迹节点自带双时间（valid/transaction time）。
    """
    order = _find_order(order_id) if order_id else None
    track = None
    for t in _load("logistics.json"):
        if (order and t["order_id"] == order_id) or (tracking_no and t["tracking_no"] == tracking_no):
            track = t
            break

    if order is None and track is None:
        return {"error": "未找到该订单或运单的物流信息，请核对订单号"}

    if track is None:
        # 订单存在但无在途轨迹：返回订单当前状态（如已签收）
        return {
            "order_id": order["order_id"],
            "status": order["status"],
            "nodes": [],
            "note": "该订单当前无在途物流轨迹",
        }

    return {
        "order_id": track["order_id"],
        "tracking_no": track["tracking_no"],
        "expected_delivery": track["expected_delivery"],
        "nodes": [
            {"time": n["valid_time"], "location": n["location"], "description": n["description"]}
            for n in track["nodes"]
        ],
    }


# ---------------------------------------------------------------- 查订单

def query_order(order_id: str) -> dict:
    """查询订单详情：商品、时间、状态、双时间状态轨迹、退货申请信息。

    退货申请信息 = 种子数据（orders.json）与实时受理记录（Redis）的合并，
    保证"刚受理的申请"立即可查（问题 1/2 修复的数据基础）。
    """
    order = _find_order(order_id)
    if order is None:
        return {"error": "未找到该订单，请核对订单号"}

    return {
        "order_id": order["order_id"],
        "product": order["product"],
        "placed_at": order["placed_at"],
        "signed_at": order["signed_at"],
        "freight_insurance": order["freight_insurance"],
        "status": order["status"],
        # 双时间状态轨迹：valid_time 为业务发生时间，transaction_time 为系统记录时间
        "status_timeline": order["status_timeline"],
        "return_request": order.get("return_request") or _live_return_request(order_id),
        "issue": order.get("issue"),
    }


# ---------------------------------------------------------------- 发起退货

def _days_since_signed_next_day(signed_at: str) -> int:
    """计算「自签收次日起」的第几天（RET-001 口径：签收次日为第 1 天）。"""
    signed = datetime.strptime(signed_at, "%Y-%m-%d %H:%M:%S").date()
    return (date.today() - signed).days


def apply_return(order_id: str, reason: str = "") -> dict:
    """发起退货申请（最小资格校验版）。

    当前仅做时间窗口校验；完整判定（不支持品类清单、商品完好条件、运费险分摊、
    双时间完整口径）由业务规则引擎模块实现后替换本函数——这是刻意留下的扩展点。

    规则口径（RET-001 / RET-002，签收次日起算）：
    - 七天无理由：第 1~7 天可退；
    - 质量问题：第 1~15 天可退换。
    """
    order = _find_order(order_id)
    if order is None:
        return {"error": "未找到该订单，请核对订单号"}
    if order["signed_at"] is None:
        return {"error": "该订单尚未签收，暂不能申请退货"}

    day = _days_since_signed_next_day(order["signed_at"])
    is_quality = "质量" in reason
    window = 15 if is_quality else 7
    rule_id = "RET-002" if is_quality else "RET-001"

    if day > window:
        # 超窗拒绝：这是合法的业务结论（不是执行错误），返回结构化拒绝结果
        return {
            "decision": "rejected",
            "rule_id": rule_id,
            "signed_day": day,
            "window_days": window,
            "reason": reason,
            "suggestion": "已超过退换货窗口，可查询品类保修政策" if is_quality else "可确认是否属于质量问题（质量问题窗口为 15 天）",
        }

    # 受理：记录退货申请到 Redis（模拟真实系统的退货单，规则引擎模块会接管完整流程）
    r = _redis()
    r.hset(
        f"return_request:{order_id}",
        mapping={
            "order_id": order_id,
            "reason": reason,
            "applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "state": "待商家审核",
            "signed_day": day,
            "rule_id": rule_id,
        },
    )
    return {
        "decision": "approved",
        "rule_id": rule_id,
        "signed_day": day,
        "window_days": window,
        "reason": reason,
        "freight_insurance": order["freight_insurance"],
        "next_steps": ["商家将在 24 小时内审核", "审核通过后 7 天内寄出商品", "验货合格后 1-3 个工作日退款"],
    }


# ---------------------------------------------------------------- 创建工单

def create_ticket(user_id: str, issue_type: str, description: str, order_id: str = "") -> dict:
    """创建人工客服工单：把已收集的信息预填进工单（PRD 4.5 工单预填），返回工单号。

    工单号格式 WO-YYYYMMDD-NNN，计数器存 Redis（INCR 原子自增），
    工单详情存 Redis Hash——模拟真实工单系统的存储形态。
    """
    r = _redis()
    seq = r.incr("ticket:counter")
    ticket_id = f"WO-{time.strftime('%Y%m%d')}-{seq:03d}"
    r.hset(
        f"ticket:{ticket_id}",
        mapping={
            "user_id": user_id,
            "order_id": order_id or "",
            "issue_type": issue_type,
            "description": description,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "state": "待处理",
        },
    )
    return {"ticket_id": ticket_id, "state": "待处理", "created_at": time.strftime("%Y-%m-%d %H:%M:%S")}


# ---------------------------------------------------------------- 查保修政策

def query_warranty(category: str) -> dict:
    """按品类查保修政策（查表规则 WAR-*，数据源 warranty_policies.json）。

    精确匹配品类名；未命中时返回全部可用品类，供用户选择。
    """
    policies = _load("rules/warranty_policies.json")["policies"]
    for p in policies:
        if p["category"] == category:
            return {
                "rule_id": p["rule_id"],
                "category": p["category"],
                "examples": p["examples"],
                "whole_unit_months": p["whole_unit_months"],
                "key_parts_months": p["key_parts_months"],
                "key_parts_note": p["key_parts_note"],
                "notes": p["notes"],
            }
    return {"error": f"未找到品类「{category}」的保修政策，可选品类：{', '.join(p['category'] for p in policies)}"}


# ---------------------------------------------------------------- 查退货进度

def query_return_progress(order_id: str) -> dict:
    """查询退货申请进度与审核时效（RET-004 取数，问题 2 修复方案 B）。

    修复 LLM 幻觉根源：此前"什么时候审核"落到工具层时，LLM 没有任何工具
    能查审核时效，只能从训练知识里猜（用户实测猜出了 48 小时——错误事实）。
    本工具把审核时效作为可查询数据暴露给 LLM，让它有据可答、不再猜。
    """
    order = _find_order(order_id)
    if order is None:
        return {"error": "未找到该订单，请核对订单号"}

    # 合并种子数据与实时受理记录（与 query_order 同一口径）
    rr = order.get("return_request") or _live_return_request(order_id)
    rp = _load("rules/return_rules.json")["return_process"]

    if rr and rr.get("state") in ("待商家审核", "等待商家审核"):
        return {
            "order_id": order_id,
            "has_request": True,
            "state": rr["state"],
            "reason": rr.get("reason", ""),
            "applied_at": rr.get("applied_at", ""),
            "audit_hours": rp["audit_hours"],
            "send_back_days": rp["send_back_days"],
            "refund_days": rp["refund_days"],
        }
    if rr:
        # 退货流程已结束（如退款完成）
        return {
            "order_id": order_id,
            "has_request": True,
            "state": rr["state"],
            "reason": rr.get("reason", ""),
            "note": "退货流程已结束",
        }
    return {"order_id": order_id, "has_request": False, "note": "该订单尚未提交退货申请"}


# ---------------------------------------------------------------- 转人工

def request_human(reason: str) -> dict:
    """LLM 主动请求转人工的显式通道：返回转人工话术所需的上下文。

    实际的转人工话术与工单预填由 tool_layer 模板组装（决策 3：模板化，不回传 LLM）。
    """
    return {"reason": reason, "handoff": True}
