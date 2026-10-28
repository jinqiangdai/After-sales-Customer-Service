"""最小 L1（当前会话上下文）：Redis 存会话状态——当前意图、槽位、状态机位置。

四层记忆完整实现（L2/L3/L4 + 双时间 + 读写规则）在记忆模块阶段补齐，
本阶段只实现 L1 的最小可用形态：get / set / touch / clear + TTL。
会话超时（TTL 30 分钟）对应 PRD 4.4「会话超时重置」。
"""
import json

import redis

from app.config import settings

SESSION_TTL_SECONDS = 30 * 60


class SessionState:
    """L1 会话状态存取。"""

    def __init__(self) -> None:
        # redis-py 惰性连接：首次命令时才真正连接，Redis 未启动时构造不报错
        self._r = redis.Redis.from_url(settings.redis_url, decode_responses=True)

    def _key(self, session_id: str) -> str:
        return f"session:{session_id}"

    def get(self, session_id: str) -> dict | None:
        raw = self._r.get(self._key(session_id))
        return json.loads(raw) if raw else None

    def set(self, session_id: str, state: dict) -> None:
        self._r.set(self._key(session_id), json.dumps(state, ensure_ascii=False), ex=SESSION_TTL_SECONDS)

    def touch(self, session_id: str) -> None:
        """续期：每次有活动时刷新 TTL。"""
        self._r.expire(self._key(session_id), SESSION_TTL_SECONDS)

    def clear(self, session_id: str) -> None:
        self._r.delete(self._key(session_id))
