"""漏斗 C-1 规则层：关键词/正则 + 状态机，秒级拦截简单请求（占绝大多数）。

输入：当前消息 + 会话状态（最小 L1）
输出：统一漏斗结果结构（决策 4），未命中则放行到 C-2 上下文层。

状态机规则（决策 3）：多轮流程中的确定性推进依赖 L1 会话状态——
如退货流程中追问"运费谁出"，直接命中运费险规则分支，不起新意图。
"""
from app.memory.session_state import SessionState
from app.rules.rule_matcher import RuleMatcher

# 状态机确定性推进规则：流程内追问 → 直接分派，不重新走意图识别
FLOW_FOLLOWUPS: dict[str, list[dict]] = {
    "退换货申请": [
        {
            "rule_id": "SM-001",
            "keywords": ["运费", "邮费", "快递费"],
            "intent": "退换货申请",
            "next_action": "运费险规则判定",
            "note": "退货流程中追问运费 → 直接命中运费险规则（FRE-*），不起新意图",
        }
    ],
}

# 各意图的下一步动作（与 PRD 4.3 结构化输出衔接）
NEXT_ACTIONS = {
    "转人工": "转人工",
    "查物流": "查询物流",
    "退换货申请": "规则引擎判定退换货资格",
    "质量投诉": "收集投诉要素",
    "商品参数咨询": "查品类保修表",
}


class RuleLayer:
    """C-1 规则层。"""

    def __init__(self) -> None:
        self._matcher = RuleMatcher()
        self._sessions = SessionState()

    def process(self, session_id: str, text: str) -> dict:
        """处理一条消息，返回统一漏斗结果结构。"""
        # 1. 状态机：当前会话处于某流程中，且消息命中该流程的追问关键词
        state = self._sessions.get(session_id)
        if state and state.get("intent"):
            for rule in FLOW_FOLLOWUPS.get(state["intent"], []):
                if any(k in text for k in rule["keywords"]):
                    return {
                        "matched": True,
                        "layer": "rule",
                        "intent": rule["intent"],
                        "confidence": 1.0,
                        "rule_id": rule["rule_id"],
                        "slots": {},
                        "next_action": rule["next_action"],
                    }

        # 2. 关键词/正则匹配
        result = self._matcher.match(text)
        if result:
            return {
                "matched": True,
                "layer": "rule",
                **result,
                "next_action": NEXT_ACTIONS[result["intent"]],
            }

        # 3. 未命中 → 放行到 C-2 上下文层
        return {"matched": False, "layer": "rule"}
