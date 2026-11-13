"""记忆统一入口（MemoryManager）：L1~L4 的编排。

- get_context(user_id, text)：会话开场前的记忆召回——L2 档案（含未完成事项）+
  L3 上次摘要 + L4 相关案例 → 组装背景上下文注入工具层，并生成开场提醒语；
- summarize(session_id, user_id)：会话结束 L1 → L3（沉淀链路）；
- delete_user(user_id)：删除合规（规则 4）——级联清理 L2/L3/L4 与该用户工单。
"""
from app.memory.profile_store import ProfileStore
from app.memory.semantic_store import SemanticStore
from app.memory.session_state import SessionState
from app.memory.summary_store import SummaryStore
from app.rules import data_access as da


class MemoryManager:
    """四层记忆的统一入口。"""

    def __init__(self) -> None:
        self.profiles = ProfileStore()      # L2
        self.summaries = SummaryStore()     # L3
        self.semantic = SemanticStore()     # L4
        self.sessions = SessionState()      # L1（最小版已有）

    def get_context(self, user_id: str | None, text: str) -> dict:
        """会话开场召回：返回 {context: 背景文本或 None, pending_note: 开场提醒或 None}。"""
        if not user_id:
            return {"context": None, "pending_note": None}

        parts: list[str] = []
        pending_note = None

        # L2 档案 + 未完成事项（开场提醒的活演示）
        profile = self.profiles.get(user_id)
        if profile:
            parts.append(
                f"用户档案：{profile.get('name')}（{profile.get('member_level')}），"
                f"信用{profile.get('credit_status')}，偏好主题{profile.get('theme_preference')}"
            )
            pendings = profile.get("pending_items") or []
            if pendings:
                parts.append("未完成事项：" + "；".join(pendings))
                pending_note = "提醒：" + "；".join(pendings) + "。"

        # L3 上次会话摘要
        summary = self.summaries.get(user_id)
        if summary:
            parts.append(
                f"上次会话摘要：诉求「{summary['诉求']}」，待办：{'、'.join(summary['待办'])}，"
                f"结论：{summary['结论']}"
            )

        # L4 相关历史案例（语义召回，规则 3 相关性）
        cases = self.semantic.recall(user_id, text)
        if cases:
            parts.append(
                "相关历史案例：" + "；".join(
                    f"{c['metadata']['type']}（{c['metadata']['happened_at'][:10]}，{c['document'][:50]}…）"
                    for c in cases
                )
            )

        return {"context": "\n".join(parts) if parts else None, "pending_note": pending_note}

    def summarize(self, session_id: str, user_id: str) -> dict | None:
        """会话结束：L1 压缩进 L3，随后清理 L1（沉淀链路）。"""
        state = self.sessions.get(session_id)
        if not state:
            return None
        summary = self.summaries.save(user_id, state)
        self.sessions.clear(session_id)
        return summary

    def delete_user(self, user_id: str) -> dict:
        """删除合规（规则 4）：级联清理档案 / 摘要 / 语义案例 / 该用户的工单。"""
        self.profiles.delete(user_id)
        self.summaries.delete(user_id)
        self.semantic.delete_user(user_id)
        # 工单：扫描 Redis 中的工单 Hash 并删除该用户的（存 user_id 字段）。
        # 注意匹配模式用 ticket:WO-*：ticket:counter 是字符串型计数器（INCR），
        # 混进来 hget 会报 WRONGTYPE（实测踩坑）
        r = da.redis_client()
        for key in r.keys("ticket:WO-*"):
            if r.hget(key, "user_id") == user_id:
                r.delete(key)
        return {"deleted": user_id}
