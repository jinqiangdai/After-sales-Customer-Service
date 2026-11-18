"""漏斗 C-1 规则层：全局时效追问 + 关键词/正则 + 槽位填充，秒级拦截简单请求。

输入：当前消息 + 会话状态（最小 L1）+ 可选 user_id（多订单兜底用）
输出：统一漏斗结果结构，未命中则放行到 C-2 上下文层。

全局时效追问规则组（2026-11-18 升级，用户实测发现）：
审核/退款到账/寄回时限/运费四条追问**不依赖会话意图**——此前绑定在
"退换货申请"流程上，用户实测"退款多久能到账"在非退货会话里被"退款"
强词抢判成新的退货申请（同类问题第二次出现，第一次是审核时效）。
设计约束（用户补充）：
1. 优先级最高——先于意图关键词匹配，避免"退款"强词抢判；
2. 只读——命中结果 intent=None，不修改会话意图，防止状态污染；
3. 多订单兜底——消息未带单号时收集候选（历史槽位 + 档案未完成事项），
   候选多于 1 条时主动询问哪一笔。
"""
import re

from app.funnel.actions import NEXT_ACTIONS  # 意图 → 下一步动作（与上下文层共用）
from app.memory.profile_store import ProfileStore
from app.memory.session_state import SessionState
from app.rules.engine import FreightEngine  # 运费险判定统一走业务规则引擎（FRE-*）
from app.rules.rule_loader import load_rules
from app.rules.rule_matcher import RuleMatcher
from app.tools.executors import query_order

# 需要订单号才能继续的意图（槽位填充的适用范围）
SLOT_ORDER_INTENTS = ("查物流", "退换货申请", "质量投诉")

# 闲聊/确认快路径（2026-11-18 修复）：正常对话的确认与寒暄**不参与 streak 计数**——
# 此前"好的/好"被判为澄清追问（TOOL-CLARIFY），连续两次触发自动转人工（用户实测）。
# 纯字母碎片（拼音输入如 "hao"）同属闲聊路径。
CHAT_GREETINGS = ["你好", "您好", "在吗", "嗨"]
CHAT_ACKS = ["好的", "好", "嗯", "哦", "谢谢", "知道了", "行", "可以", "没事", "拜拜", "再见", "ok", "OK", "Ok"]

# 全局时效追问规则组：数据驱动，一条循环处理。
# - type="review"：需"进行中退货申请"前置条件——查申请真实状态，
#   有申请答对应时效（field 取自 return_rules.json → return_process），
#   无申请/已结束如实说明（防答非所问）；
# - type="freight"：按订单运费险答（无需申请状态）。
# 触发短语刻意选精确短语：与申请意图词（如"退款"）不重叠，防误伤。
GLOBAL_FOLLOWUPS = [
    {
        "rule_id": "SM-REVIEW",
        "phrases": ["什么时候审核", "多久审核", "审核要多久", "能审核", "审核时效", "审核进度", "什么时候能审核"],
        "type": "review",
        "field": "audit_hours",
        "template": "商家将在 {value} 小时内完成审核（规则 RET-004）。",
    },
    {
        "rule_id": "SM-004",
        "phrases": ["到账", "退款多久", "钱什么时候", "多久到账"],
        "type": "review",
        "field": "refund_days",
        "template": "验货合格后，退款将在 {value} 到账至原支付账户（规则 RET-004）。",
    },
    {
        "rule_id": "SM-003",
        "phrases": ["寄回", "寄出去", "怎么寄"],
        "type": "review",
        "field": "send_back_days",
        "template": "审核通过后，您需要在 {value} 天内寄出商品并上传运单号（规则 RET-004）。",
    },
    {
        "rule_id": "SM-001",
        "phrases": ["运费", "邮费", "快递费"],
        "type": "freight",
    },
]


class RuleLayer:
    """C-1 规则层。"""

    def __init__(self) -> None:
        self._matcher = RuleMatcher()
        self._sessions = SessionState()

    def process(self, session_id: str, text: str, user_id: str | None = None) -> dict:
        """处理一条消息，返回统一漏斗结果结构。

        处理顺序：全局时效追问（最高优先级、只读）→ 意图关键词（话题切换）
        → 槽位填充（会话意图继续）→ 无意图纯订单号（查详情并引导）。
        """
        state = self._sessions.get(session_id)
        slots_in_text = self._matcher.extract_slots(text)

        # ---- 1. 全局时效追问（用户补充 1：优先级高于意图关键词；补充 2：只读）----
        for rule in GLOBAL_FOLLOWUPS:
            if any(p in text for p in rule["phrases"]):
                reply = self._answer_followup(rule, state, slots_in_text, user_id)
                return {
                    "matched": True,
                    "layer": "rule",
                    # 只读约束：intent=None——pipeline 的 _finish 仅在 intent 非空时
                    # 才回写会话意图，时效查询不污染会话状态
                    "intent": None,
                    "confidence": 1.0,
                    "rule_id": rule["rule_id"],
                    "slots": slots_in_text,
                    "next_action": "时效追问解答",
                    "reply": reply,
                }

        # ---- 1.5 闲聊/确认快路径（不计 streak：闲聊不触发自动转人工）----
        # 纯字母（拼音碎片）或寒暄/确认词 → 确定性礼貌回复，零 LLM
        if text in CHAT_GREETINGS or text in CHAT_ACKS or (text.isascii() and text.isalpha()):
            return {
                "matched": True,
                "layer": "rule",
                "intent": None,
                "confidence": 1.0,
                "rule_id": "RULE-CHAT",
                "slots": {},
                "next_action": "闲聊回应",
                "reply": self._chat_reply(text),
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

        # ---- 3. 槽位填充（A1）：会话有意图且消息含订单号 → 填槽/覆盖继续原意图 ----
        if state and state.get("intent") in SLOT_ORDER_INTENTS and slots_in_text.get("order_id"):
            return {
                "matched": True,
                "layer": "rule",
                "intent": state["intent"],
                "confidence": 1.0,
                "rule_id": "SM-SLOT",
                "slots": slots_in_text,
                "next_action": NEXT_ACTIONS[state["intent"]],
            }

        # ---- 4. 无意图纯订单号：查订单详情并引导 ----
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

    def _answer_followup(self, rule: dict, state: dict | None, slots_in_text: dict, user_id: str | None) -> dict:
        """全局时效追问的答案生成：数据驱动 + 前置条件 + 多订单兜底。"""
        order_id = slots_in_text.get("order_id") or (state or {}).get("slots", {}).get("order_id")
        if not order_id:
            # 多订单兜底（用户补充 3）：候选 = 历史槽位订单号 + 档案未完成事项中的订单号
            cands = self._candidate_orders(state, user_id)
            if len(cands) == 1:
                order_id = cands[0]
            elif len(cands) > 1:
                return {
                    "type": "text",
                    "content": "请问您要查询哪一笔订单？（" + " / ".join(cands) + "）",
                    "actions": [],
                }
            else:
                return {"type": "text", "content": "请提供您的订单号，我帮您查询。", "actions": []}

        # 运费类：按订单运费险答（FRE-*），无需退货申请状态
        if rule["type"] == "freight":
            freight = FreightEngine().evaluate(order_id)
            return {"type": "text", "content": freight["content"], "actions": []}

        # review 类：前置条件——查退货申请真实状态，有进行中申请才答时效
        order = query_order(order_id)
        if "error" in order:
            return {"type": "text", "content": order["error"], "actions": []}
        rr = order.get("return_request")
        if rr and rr.get("state") in ("待商家审核", "等待商家审核"):
            value = load_rules("return_rules.json")["return_process"][rule["field"]]
            prefix = (
                f"您的退货申请（{rr.get('reason', '')}）已于 {str(rr.get('applied_at', ''))[:16]} 提交，"
                f"当前状态：{rr['state']}。"
            )
            return {"type": "text", "content": prefix + rule["template"].format(value=value), "actions": []}
        if rr:
            return {
                "type": "text",
                "content": f"您的退货申请当前状态：{rr['state']}（{rr.get('reason', '')}）。退货流程已结束。",
                "actions": [],
            }
        return {"type": "text", "content": "查询到您的订单尚未提交退货申请。需要我帮您发起退货申请吗？", "actions": []}

    def _chat_reply(self, text: str) -> dict:
        """闲聊/确认的确定性回复（寒暄与确认分开话术）。"""
        if text in CHAT_GREETINGS:
            content = "您好，我是售后智能客服，请问有什么可以帮您？（查物流 / 申请退货 / 咨询保修政策）"
        else:
            content = "不客气～请问还有什么可以帮您？"
        return {"type": "text", "content": content, "actions": []}

    def _candidate_orders(self, state: dict | None, user_id: str | None) -> list:
        """多订单候选收集：历史槽位订单号 + 档案未完成事项中的订单号（去重保序）。"""
        cands: list[str] = []
        order_id = (state or {}).get("slots", {}).get("order_id")
        if order_id:
            cands.append(order_id)
        if user_id:
            profile = ProfileStore().get(user_id)
            for item in (profile or {}).get("pending_items") or []:
                cands.extend(re.findall(r"\d{12}", item))
        return list(dict.fromkeys(cands))
