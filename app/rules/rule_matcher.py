"""规则匹配引擎（决策 2）：否定词排除 → 正则槽位提取 → 关键词匹配（优先级取最高）。

匹配顺序说明：先做否定排除避免"我不要退货"误判；
正则提取订单号/运单号等格式特征到槽位；
关键词按 priority 取最高命中（转人工显式指令优先级最高）。
"""
import re

from app.rules.rule_loader import load_rules


class RuleMatcher:
    """意图分派规则匹配器。"""

    def __init__(self) -> None:
        self._rules = load_rules("intent_rules.json")

    def extract_slots(self, text: str) -> dict:
        """正则槽位提取（格式特征）：独立方法，供状态机槽位填充复用。"""
        slots: dict[str, str] = {}
        for pattern in self._rules["patterns"]:
            m = re.search(pattern["regex"], text)
            if m:
                slots[pattern["slot"]] = m.group(0)
        return slots

    def is_bare_order_id(self, text: str) -> bool:
        """判断消息是否为纯订单号（整段只有订单号）——槽位填充的触发条件。

        用户回复"202610180003"这种纯数字时没有意图关键词，
        常规关键词匹配必然落空，需由状态机接住（A1 槽位填充）。
        """
        for pattern in self._rules["patterns"]:
            if pattern["slot"] == "order_id" and re.fullmatch(pattern["regex"], text):
                return True
        return False

    def match(self, text: str) -> dict | None:
        """匹配文本，命中返回 {intent, rule_id, slots, confidence}，未命中返回 None。"""
        # 1. 否定词排除
        for neg in self._rules["negations"]:
            if neg in text:
                return None

        # 2. 正则槽位提取（格式特征）
        slots = self.extract_slots(text)

        # 3. 关键词匹配，优先级取最高（同级按规则表顺序，先到先得）
        best: dict | None = None
        for rule in self._rules["rules"]:
            if any(k in text for k in rule["keywords"]):
                if best is None or rule["priority"] > best["priority"]:
                    best = rule

        if best is None:
            return None
        return {
            "intent": best["intent"],
            "rule_id": best["rule_id"],
            "slots": slots,
            "confidence": 1.0,  # 规则命中即确定，置信度恒为 1
        }
