"""工具执行函数：C-3 工具层调用的 7 个工具的后端实现。

数据访问统一走 app.rules.data_access（订单/物流/规则表/Redis），
退换货判定统一走 app.rules.engine（业务规则引擎，PRD 4.3）——
本模块只做"工具 → 数据/引擎"的薄封装，不内嵌业务判定逻辑。

约定：所有执行函数返回 dict；失败时返回 {"error": "原因"}，
成功时返回业务数据，由 tool_layer 的模板组装成结构化回复。
"""
import time

from app.rules import data_access as da
from app.rules.engine import ReturnEngine


# ---------------------------------------------------------------- 查物流

def query_logistics(order_id: str = None, tracking_no: str = None) -> dict:
    """查询物流轨迹与当前状态。

    优先按 order_id 找到订单，再从 logistics.json 取轨迹；
    仅凭 tracking_no 时反查运单。轨迹节点自带双时间（valid/transaction time）。
    """
    order = da.find_order(order_id) if order_id else None
    track = None
    for t in da.load_data("logistics.json"):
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
    保证"刚受理的申请"立即可查。
    """
    order = da.find_order(order_id)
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
        "return_request": order.get("return_request") or da.live_return_request(order_id),
        "issue": order.get("issue"),
    }


# ---------------------------------------------------------------- 发起退货

def apply_return(order_id: str, reason: str = "") -> dict:
    """发起退货申请：薄封装——完整判定链在业务规则引擎（app/rules/engine，PRD 4.3）。

    判定链：订单存在 → 未签收 → 品类排除 → 重复申请 → 时间窗口 → 受理+运费险+流程指引。
    返回 {decision: approved/rejected/error, rule_id, reject_type, ...}。
    """
    return ReturnEngine().evaluate(order_id, reason)


# ---------------------------------------------------------------- 创建工单

def create_ticket(user_id: str, issue_type: str, description: str, order_id: str = "") -> dict:
    """创建人工客服工单：把已收集的信息预填进工单（PRD 4.5 工单预填），返回工单号。

    工单号格式 WO-YYYYMMDD-NNN，计数器存 Redis（INCR 原子自增），
    工单详情存 Redis Hash——模拟真实工单系统的存储形态。
    """
    r = da.redis_client()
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
    policies = da.load_data("rules/warranty_policies.json")["policies"]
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
    """查询退货申请进度与审核时效（RET-004 取数）。

    修复 LLM 幻觉根源：此前"什么时候审核"落到工具层时，LLM 没有任何工具
    能查审核时效，只能从训练知识里猜（用户实测猜出了 48 小时——错误事实）。
    本工具把审核时效作为可查询数据暴露给 LLM，让它有据可答、不再猜。
    """
    order = da.find_order(order_id)
    if order is None:
        return {"error": "未找到该订单，请核对订单号"}

    # 合并种子数据与实时受理记录（与 query_order 同一口径）
    rr = order.get("return_request") or da.live_return_request(order_id)
    rp = da.load_data("rules/return_rules.json")["return_process"]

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

    实际的转人工话术与工单预填由 pipeline 统一执行器处理。
    """
    return {"reason": reason, "handoff": True}
