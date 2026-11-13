"""L2 结构化用户档案（Redis Hash + 双时间历史，技术选型第 5 节）。

存储设计（决策 1 · 方案 A）：
- 当前值存 Hash（精确读写，字段即 Hash field，值统一 JSON 序列化）；
- 每次更新追加一条变更事件到 history list，事件带双时间：
  valid_time（新值生效时间）+ transaction_time（系统记录时间）；
- 种子数据 data/users.json 首次访问时加载进 Redis（幂等，重启不丢）。

读写规则落地：
- 写入高价值（规则 1）：只接受 schema 内字段，闲聊等低价值数据进不来；
- 更新防覆盖（规则 2）：字段级策略——pending_items 合并不覆盖未解决事项、
  default_address 变更追加历史、其余覆盖（历史保留在 history list）。
"""
import json
import time

from app.rules import data_access as da

# 档案 schema：白名单字段（写入高价值过滤的边界）
PROFILE_FIELDS = {
    "name", "member_level", "registered_at", "theme_preference",
    "contact_preference", "credit_status", "default_address", "pending_items",
}

# 字段更新策略：merge=合并列表（不覆盖未解决事项）/ append=当前值即新值、历史在 list / overwrite=覆盖
FIELD_STRATEGY = {
    "pending_items": "merge",
    "default_address": "append",
}

HISTORY_LIMIT = 20  # 变更历史保留条数（防止 list 无限增长）


class ProfileStore:
    """L2 用户档案读写。"""

    def __init__(self) -> None:
        self._r = da.redis_client()
        self._seed()

    def _key(self, user_id: str) -> str:
        return f"user:{user_id}:profile"

    def _history_key(self, user_id: str) -> str:
        return f"user:{user_id}:profile_history"

    def _seed(self) -> None:
        """首次访问时把 users.json 种子档案加载进 Redis（幂等：已存在则跳过）。"""
        users = da.load_data("users.json")
        for u in users:
            if not self._r.exists(self._key(u["user_id"])):
                mapping = {k: json.dumps(v, ensure_ascii=False) for k, v in u.items() if k != "user_id"}
                self._r.hset(self._key(u["user_id"]), mapping=mapping)

    def get(self, user_id: str) -> dict | None:
        """读取当前档案（精确读写：一次 hgetall + 反序列化）。"""
        raw = self._r.hgetall(self._key(user_id))
        if not raw:
            return None
        return {k: json.loads(v) for k, v in raw.items()}

    def update(self, user_id: str, field: str, value) -> dict:
        """更新单个字段（带高价值过滤 + 防覆盖策略 + 双时间历史）。"""
        # 写入高价值（规则 1）：只接受 schema 内字段
        if field not in PROFILE_FIELDS:
            return {"error": f"字段「{field}」不在档案 schema 内，已拒绝写入"}

        current = self.get(user_id) or {}
        old = current.get(field)
        strategy = FIELD_STRATEGY.get(field, "overwrite")

        new = value
        if strategy == "merge" and isinstance(old, list) and isinstance(value, list):
            # 合并且去重：新投诉不覆盖未解决的旧投诉
            new = list(dict.fromkeys(old + value))

        now = time.strftime("%Y-%m-%d %H:%M:%S")
        self._r.hset(self._key(user_id), field, json.dumps(new, ensure_ascii=False))
        # 变更事件追加（双时间：valid_time 新值生效时间 / transaction_time 系统记录时间）
        event = {
            "field": field,
            "old": old,
            "new": new,
            "strategy": strategy,
            "valid_time": now,
            "transaction_time": now,
        }
        self._r.rpush(self._history_key(user_id), json.dumps(event, ensure_ascii=False))
        self._r.ltrim(self._history_key(user_id), -HISTORY_LIMIT, -1)
        return {"field": field, "new": new, "strategy": strategy}

    def history(self, user_id: str) -> list:
        """变更历史（双时间轨迹），用于"防覆盖旧状态"的可追溯证明。"""
        return [json.loads(x) for x in self._r.lrange(self._history_key(user_id), 0, -1)]

    def delete(self, user_id: str) -> None:
        self._r.delete(self._key(user_id), self._history_key(user_id))
