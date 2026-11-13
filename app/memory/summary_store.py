"""L3 近期摘要（Redis JSON + TTL 30 天，技术选型第 5 节）。

L1→L3 沉淀链路：会话结束时把 L1 会话状态压缩为结构化摘要——
诉求=intent、进度=会话状态、待办=缺失槽位、结论=最后一条助手回复。
模板化提取零 LLM 成本（LLM 压缩记为可选升级）；下次会话开场注入，
避免重开话题时从头解释（节省 Token）。
"""
import json
import time

from app.rules import data_access as da

SUMMARY_TTL = 30 * 24 * 3600  # 30 天


class SummaryStore:
    """L3 近期摘要读写。"""

    def __init__(self) -> None:
        self._r = da.redis_client()

    def _key(self, user_id: str) -> str:
        return f"user:{user_id}:summary"

    def save(self, user_id: str, state: dict) -> dict:
        """从 L1 会话状态压缩出结构化摘要（模板化提取）。"""
        history = state.get("history") or []
        last_assistant = next((h["content"] for h in reversed(history) if h["role"] == "assistant"), "")
        summary = {
            "诉求": state.get("intent") or "未明确",
            "待办": self._missing_slots(state),
            "结论": last_assistant[:200],  # 截断防止摘要膨胀
            "会话时间": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._r.set(self._key(user_id), json.dumps(summary, ensure_ascii=False), ex=SUMMARY_TTL)
        return summary

    def _missing_slots(self, state: dict) -> list:
        """待办 = 需要但未收集的槽位（如未提供订单号），下次会话可继续追问。"""
        slots = state.get("slots") or {}
        intent = state.get("intent")
        missing = []
        if intent in ("查物流", "退换货申请", "质量投诉") and not slots.get("order_id"):
            missing.append("订单号未提供")
        if intent == "查物流" and not slots.get("tracking_no"):
            missing.append("运单号未提供")
        return missing or ["无"]

    def get(self, user_id: str) -> dict | None:
        raw = self._r.get(self._key(user_id))
        return json.loads(raw) if raw else None

    def delete(self, user_id: str) -> None:
        self._r.delete(self._key(user_id))
