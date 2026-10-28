"""漏斗 C-1 规则层：关键词/正则 + 状态机，秒级拦截简单请求（占绝大多数）。

输入：当前消息 + 会话状态（最小 L1）
输出：统一漏斗结果结构（决策 4），未命中则放行到 C-2 上下文层。

状态机（决策 3，方案 A 扩展）：
1. 槽位填充（A1）：会话有意图、缺订单号、消息是纯订单号 → 填槽继续原意图——
   修复"用户回复订单号后客服再问一遍"的缺陷；
2. 流程追问（A2）：流程内的确定性追问（运费/审核时效/寄回时限/退款到账）
   直接从规则表取数作答（数据驱动：改规则表即改回答），不起新意图、
   零 LLM 成本——修复"什么时候审核"无人可答的缺陷。
"""
from app.funnel.actions import NEXT_ACTIONS  # 意图 → 下一步动作（与上下文层共用）
from app.memory.session_state import SessionState
from app.rules.rule_loader import load_rules
from app.rules.rule_matcher import RuleMatcher
from app.tools.executors import query_order

# 需要订单号才能继续的意图（槽位填充的适用范围）
SLOT_ORDER_INTENTS = ("查物流", "退换货申请", "质量投诉")

# 流程追问规则（A2）：answer 的 path 指向 return_rules.json 的取数路径，
# template 用 {value} 占位——数值全部来自规则表，改表即改回答。
FLOW_FOLLOWUPS: dict[str, list[dict]] = {
    "退换货申请": [
        {
            "rule_id": "SM-001",
            "keywords": ["运费", "邮费", "快递费"],
            "intent": "退换货申请",
            "next_action": "运费险规则判定",
            "answer": "freight",  # 特殊值：需要查订单的运费险标志（FRE-*）
        },
        {
            "rule_id": "SM-002",
            "keywords": ["审核"],
            "intent": "退换货申请",
            "next_action": "流程时效查询",
            "answer": {
                "path": ["return_process", "audit_hours"],
                "template": "退货申请提交后，商家将在 {value} 小时内完成审核。",
            },
        },
        {
            "rule_id": "SM-003",
            "keywords": ["寄回", "寄出去", "怎么寄"],
            "intent": "退换货申请",
            "next_action": "流程时效查询",
            "answer": {
                "path": ["return_process", "send_back_days"],
                "template": "审核通过后，您需要在 {value} 天内寄出商品并上传运单号。",
            },
        },
        {
            "rule_id": "SM-004",
            "keywords": ["到账", "退款多久", "钱什么时候"],
            "intent": "退换货申请",
            "next_action": "流程时效查询",
            "answer": {
                "path": ["return_process", "refund_days"],
                "template": "验货合格后，退款将在 {value} 到账至原支付账户。",
            },
        },
    ],
}


class RuleLayer:
    """C-1 规则层。"""

    def __init__(self) -> None:
        self._matcher = RuleMatcher()
        self._sessions = SessionState()

    def process(self, session_id: str, text: str) -> dict:
        """处理一条消息，返回统一漏斗结果结构。"""
        state = self._sessions.get(session_id)
        if state and state.get("intent"):
            # ---- 0. 槽位填充（A1）：纯订单号消息接住并继续原意图 ----
            if (
                state["intent"] in SLOT_ORDER_INTENTS
                and not state["slots"].get("order_id")
                and self._matcher.is_bare_order_id(text)
            ):
                return {
                    "matched": True,
                    "layer": "rule",
                    "intent": state["intent"],
                    "confidence": 1.0,
                    "rule_id": "SM-SLOT",
                    "slots": self._matcher.extract_slots(text),
                    "next_action": NEXT_ACTIONS[state["intent"]],
                }

            # ---- 1. 流程追问（A2）：数据驱动的确定性回答 ----
            for rule in FLOW_FOLLOWUPS.get(state["intent"], []):
                if any(k in text for k in rule["keywords"]):
                    return {
                        "matched": True,
                        "layer": "rule",
                        "intent": rule["intent"],
                        "confidence": 1.0,
                        "rule_id": rule["rule_id"],
                        "slots": {},
                        "next_action": rule.get("next_action", "流程追问解答"),
                        "reply": self._render_answer(rule, state),
                    }

        # ---- 2. 关键词/正则匹配 ----
        result = self._matcher.match(text)
        if result:
            return {
                "matched": True,
                "layer": "rule",
                **result,
                "next_action": NEXT_ACTIONS[result["intent"]],
            }

        # ---- 3. 未命中 → 放行到 C-2 上下文层 ----
        return {"matched": False, "layer": "rule"}

    def _render_answer(self, rule: dict, state: dict) -> dict:
        """渲染流程追问的回答（A2，数据驱动）。

        answer="freight" 特殊处理：运费承担需查订单的运费险标志（FRE-001/FRE-003）；
        其余按 path 从 return_rules.json 取数 + template 渲染。
        注意：运费险判定在业务规则引擎模块完成后迁移为正式规则执行。
        """
        spec = rule.get("answer")

        if spec == "freight":
            order_id = (state.get("slots") or {}).get("order_id")
            if order_id:
                order = query_order(order_id)
                if "error" not in order:
                    if order["freight_insurance"]:
                        return {
                            "type": "text",
                            "content": "您的订单含运费险：寄回时先垫付运费，验货退款后运费险按首重 1kg 赔付 12 元至原支付账户（规则 FRE-001）。",
                            "actions": [],
                        }
                    return {
                        "type": "text",
                        "content": "您的订单不含运费险，寄回运费需自理（规则 FRE-003）。",
                        "actions": [],
                    }
            return {
                "type": "text",
                "content": "退货运费按订单是否含运费险而定：含运费险先垫付、按首重 1kg 赔付 12 元；不含则自理。提供订单号后我可为您确认。",
                "actions": [],
            }

        value = load_rules("return_rules.json")
        for key in spec["path"]:
            value = value[key]
        return {"type": "text", "content": spec["template"].format(value=value), "actions": []}
