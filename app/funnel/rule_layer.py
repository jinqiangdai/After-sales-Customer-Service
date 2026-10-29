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

# 审核时效追问的触发短语（全局规则，问题 2 修复方案 A）：
# 用短语而非单词"审核"——"审核不通过怎么办"这类问题不应触发时效回答
REVIEW_FOLLOWUP_KEYWORDS = ["什么时候审核", "多久审核", "审核要多久", "能审核", "审核时效", "审核进度", "什么时候能审核"]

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
        """处理一条消息，返回统一漏斗结果结构。

        状态机处理顺序（优先级从高到低）：
        1. 流程追问（A2）：流程内追问词优先（如"运费谁出"必须优先于"退货"关键词，
           否则会被判成新意图而丢掉流程上下文）；
        2. 意图关键词匹配：允许话题切换（退货流程中问"到哪了"应切到查物流）；
        3. 槽位填充（A1）：无关键词命中但消息**包含**订单号（不限纯数字、
           带前缀如"订单号是 xxx"也可）→ 填槽/覆盖槽位，继续原意图；
        无会话意图时：常规匹配失败但消息含订单号 → 直接查订单详情并引导下一步。
        """
        state = self._sessions.get(session_id)
        # 消息里提取的槽位（订单号/运单号），供追问取数与槽位填充使用
        slots_in_text = self._matcher.extract_slots(text)

        if state and state.get("intent"):
            # ---- 1. 流程追问（A2）：数据驱动的确定性回答 ----
            for rule in FLOW_FOLLOWUPS.get(state["intent"], []):
                if any(k in text for k in rule["keywords"]):
                    # 追问时消息里若带了订单号，并入状态视图（如"订单 xxx 运费谁出"）
                    view = dict(state)
                    view["slots"] = {**(state.get("slots") or {}), **slots_in_text}
                    return {
                        "matched": True,
                        "layer": "rule",
                        "intent": rule["intent"],
                        "confidence": 1.0,
                        "rule_id": rule["rule_id"],
                        "slots": slots_in_text,
                        "next_action": rule.get("next_action", "流程追问解答"),
                        "reply": self._render_answer(rule, view),
                    }

            # ---- 2. 意图关键词匹配（允许话题切换）----
            result = self._matcher.match(text)
            if result:
                return {
                    "matched": True,
                    "layer": "rule",
                    **result,
                    "next_action": NEXT_ACTIONS[result["intent"]],
                }

            # ---- 3. 槽位填充（A1）：消息含订单号 → 填槽/覆盖，继续原意图 ----
            if slots_in_text.get("order_id") and state["intent"] in SLOT_ORDER_INTENTS:
                return {
                    "matched": True,
                    "layer": "rule",
                    "intent": state["intent"],
                    "confidence": 1.0,
                    "rule_id": "SM-SLOT",
                    "slots": slots_in_text,
                    "next_action": NEXT_ACTIONS[state["intent"]],
                }

        # ---- 全局审核时效追问（问题 2 修复方案 A，带前置条件）----
        # 不限会话意图："什么时候审核"在任何对话里都该被接住；
        # 且必须查退货申请的真实状态——有进行中申请才答时效，
        # 否则如实说明（修复"申请被拒后仍答审核时效"的答非所问）
        if any(k in text for k in REVIEW_FOLLOWUP_KEYWORDS):
            order_id = slots_in_text.get("order_id") or (state or {}).get("slots", {}).get("order_id")
            if order_id:
                order = query_order(order_id)  # return_request 已合并实时 Redis 记录
                rr = order.get("return_request") if "error" not in order else None
                if rr and rr.get("state") in ("待商家审核", "等待商家审核"):
                    audit_hours = load_rules("return_rules.json")["return_process"]["audit_hours"]
                    return {
                        "matched": True,
                        "layer": "rule",
                        "intent": "退换货申请",
                        "confidence": 1.0,
                        "rule_id": "SM-REVIEW",
                        "slots": slots_in_text,
                        "next_action": "流程时效查询",
                        "reply": {
                            "type": "text",
                            "content": (
                                f"您的退货申请（{rr.get('reason', '')}）已于 {str(rr.get('applied_at', ''))[:16]} 提交，"
                                f"当前状态：{rr['state']}。商家将在 {audit_hours} 小时内完成审核（规则 RET-004）。"
                            ),
                            "actions": [],
                        },
                    }
                if rr:
                    return {
                        "matched": True,
                        "layer": "rule",
                        "intent": "退换货申请",
                        "confidence": 1.0,
                        "rule_id": "SM-REVIEW",
                        "slots": slots_in_text,
                        "next_action": "流程时效查询",
                        "reply": {
                            "type": "text",
                            "content": f"您的退货申请当前状态：{rr['state']}（{rr.get('reason', '')}）。退货流程已结束。",
                            "actions": [],
                        },
                    }
                return {
                    "matched": True,
                    "layer": "rule",
                    "intent": "退换货申请",
                    "confidence": 1.0,
                    "rule_id": "SM-REVIEW",
                    "slots": slots_in_text,
                    "next_action": "流程时效查询",
                    "reply": {
                        "type": "text",
                        "content": "查询到您的订单尚未提交退货申请。需要我帮您发起退货申请吗？",
                        "actions": [],
                    },
                }
            # 没有订单号：先要单号（此时问时效必然针对某笔订单）
            return {
                "matched": True,
                "layer": "rule",
                "intent": None,
                "confidence": 1.0,
                "rule_id": "SM-REVIEW",
                "slots": {},
                "next_action": "澄清追问",
                "reply": {"type": "text", "content": "请提供您的订单号，我帮您查询审核进度。", "actions": []},
            }

        # ---- 无会话意图（或状态机未命中）：常规关键词/正则匹配 ----
        result = self._matcher.match(text)
        if result:
            return {
                "matched": True,
                "layer": "rule",
                **result,
                "next_action": NEXT_ACTIONS[result["intent"]],
            }

        # ---- 无意图纯订单号：直接查订单详情并引导（修复"开局报单号"场景）----
        if slots_in_text.get("order_id"):
            return {
                "matched": True,
                "layer": "rule",
                "intent": None,
                "confidence": 1.0,
                "rule_id": "SM-SLOT",
                "slots": slots_in_text,
                "next_action": "查询订单详情",
            }

        # ---- 未命中 → 放行到 C-2 上下文层 ----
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
