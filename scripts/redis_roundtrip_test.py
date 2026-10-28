"""Redis（Memurai）中文数据回环测试：验证 UTF-8 中文存取无损坏。

用法：.venv/Scripts/python.exe scripts/redis_roundtrip_test.py
"""
import json

import redis

r = redis.Redis(host="localhost", port=6379, decode_responses=True)

# L2 用户档案（Hash 精确读写）
r.hset(
    "test:user:1001",
    mapping={"姓名": "张三", "等级": "钻石会员", "偏好主题": "深色", "权限": "7天无理由"},
)
profile = r.hgetall("test:user:1001")
assert profile["姓名"] == "张三", f"中文损坏: {profile}"
print("L2 Hash 中文回环 ✅", profile)

# L3 近期摘要（JSON 字符串）
summary = {"诉求": "退货：外套不合身", "进度": "等待商家审核", "待办": "寄回商品"}
r.set("test:summary:1001", json.dumps(summary, ensure_ascii=False))
loaded = json.loads(r.get("test:summary:1001"))
assert loaded["诉求"] == "退货：外套不合身", f"中文损坏: {loaded}"
print("L3 JSON 中文回环 ✅", loaded)

# 清理测试数据
r.delete("test:user:1001", "test:summary:1001")
print("测试通过，测试数据已清理")
