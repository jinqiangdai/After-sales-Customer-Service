"""业务规则引擎（PRD 4.3 完整落地）。

退换货资格判定链（顺序执行、首条命中即出结论）：
1. 订单不存在 → 错误提示
2. 未签收 → 不可退
3. 品类排除检查（RET-001 excluded：内衣拆封、定制商品）
4. 已在退货流程中 → 无需重复申请（RET-005）
5. 时间窗口判定（签收次日起算）：
   7 天内 → 无理由可退（RET-001）；7~15 天质量问题 → 可退换（RET-002）；
   超窗口 → 拒绝 + 建议（非质量提示 15 天质量窗口 / 质量转保修 RET-003）
6. 受理 → 记录申请（Redis）+ 运费险判定（FRE-*）+ 流程指引（RET-004）

形态（决策 1）：数据配置化 + 代码编排——窗口天数、品类清单、赔付标准在
JSON 规则表（改表即改规则），判定顺序与条件组合在代码（清晰可测）。
不做完整 DSL 解释器：本项目规则种类少、判定链清晰，DSL 是过度设计。
设计判断：规则引擎不一定是 DSL，数据配置化 + 代码编排在本场景下性价比最优。

输出统一：{decision: approved/rejected/error, rule_id, reject_type, ...}
每个结论带 rule_id 依据——可追溯（PRD 4.3 要求）。
"""
import time

from app.rules import data_access as da
from app.rules.rule_loader import load_rules


def _reason_kind(reason: str) -> str:
    """归一化退货原因（决策 3）：质量类 / 一般类（无理由、尺码不合适等）。

    工具层 schema 已约束 reason 取值为：七天无理由 / 尺码不合适 / 质量问题 / 其他；
    归一化规则：含"质量"归 quality，其余归 general。
    """
    return "quality" if "质量" in reason else "general"


class ReturnEngine:
    """退换货资格判定链。"""

    def evaluate(self, order_id: str, reason: str = "") -> dict:
        # ---- 1. 订单不存在 ----
        order = da.find_order(order_id)
        if order is None:
            return {"decision": "error", "rule_id": None, "error": "未找到该订单，请核对订单号"}

        # ---- 2. 未签收 ----
        if order["signed_at"] is None:
            return {"decision": "error", "rule_id": None, "error": "该订单尚未签收，暂不能申请退货"}

        # ---- 3. 品类排除检查（RET-001 excluded）----
        # 注意：condition 字段（如"已拆封"）在演示数据中未建模，默认满足；
        # 正式系统由订单/商品的拆封状态字段校验
        excluded = load_rules("return_rules.json")["seven_day_no_reason"]["excluded"]
        for e in excluded:
            if order["product"]["category"] == e["category"]:
                return {
                    "decision": "rejected",
                    "rule_id": "RET-001",
                    "reject_type": "excluded",
                    "category": e["category"],
                    "reason": e["reason"],
                }

        # ---- 4. 已在退货流程中（RET-005 重复申请检查）----
        rr = order.get("return_request") or da.live_return_request(order_id)
        if rr and rr.get("state") in ("待商家审核", "等待商家审核"):
            return {
                "decision": "rejected",
                "rule_id": "RET-005",
                "reject_type": "duplicate",
                "state": rr["state"],
                "reason": rr.get("reason", ""),
            }

        # ---- 5. 时间窗口判定（签收次日起算）----
        day = da.days_since_signed_next_day(order["signed_at"])
        kind = _reason_kind(reason)
        window = 15 if kind == "quality" else 7
        rule_id = "RET-002" if kind == "quality" else "RET-001"
        if day > window:
            if kind == "quality":
                return {
                    "decision": "rejected",
                    "rule_id": "RET-003",
                    "reject_type": "window",
                    "signed_day": day,
                    "window_days": window,
                    "reason": reason,
                    "suggestion": "已超过质量问题退换货窗口，转品类保修政策处理（可查询对应品类的保修政策）",
                }
            return {
                "decision": "rejected",
                "rule_id": rule_id,
                "reject_type": "window",
                "signed_day": day,
                "window_days": window,
                "reason": reason,
                "suggestion": "可确认是否属于质量问题（质量问题窗口为 15 天，规则 RET-002）",
            }

        # ---- 6. 受理：记录申请 + 运费险判定 + 流程指引 ----
        rp = load_rules("return_rules.json")["return_process"]
        da.redis_client().hset(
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
        freight = FreightEngine().evaluate(order_id, reason)
        return {
            "decision": "approved",
            "rule_id": rule_id,
            "signed_day": day,
            "window_days": window,
            "reason": reason,
            "freight_insurance": order["freight_insurance"],
            "freight": freight,
            "next_steps": [
                f"商家将在 {rp['audit_hours']} 小时内审核",
                f"审核通过后 {rp['send_back_days']} 天内寄出商品",
                f"验货合格后 {rp['refund_days']} 退款",
            ],
        }


class FreightEngine:
    """运费险判定（FRE-001/002/003；FRE-004 换货场景预留）。"""

    def evaluate(self, order_id: str, reason: str = "") -> dict:
        order = da.find_order(order_id)
        if order is None:
            return {"rule_id": None, "content": "未找到该订单，请核对订单号"}

        # reason 为空时从退货申请记录推断（如流程中追问"运费谁出"）
        kind = _reason_kind(reason)
        if not reason:
            rr = order.get("return_request") or da.live_return_request(order_id)
            kind = _reason_kind(rr.get("reason", "")) if rr else "general"

        std = load_rules("freight_insurance.json")["compensation_standard"]
        if kind == "quality":
            return {"rule_id": "FRE-002", "content": "质量问题退换货的运费由商家承担（规则 FRE-002）。"}
        if order["freight_insurance"]:
            return {
                "rule_id": "FRE-001",
                "content": (
                    f"您的订单含运费险：寄回时先垫付运费，验货退款后运费险按首重 "
                    f"{std['first_weight_limit_kg']}kg 赔付 {std['first_weight_amount_yuan']} 元至原支付账户（规则 FRE-001）。"
                ),
            }
        return {"rule_id": "FRE-003", "content": "您的订单不含运费险，寄回运费需自理（规则 FRE-003）。"}
