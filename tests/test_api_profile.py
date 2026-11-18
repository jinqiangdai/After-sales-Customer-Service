"""档案接口与前端页面测试（用户模拟器 + 主题偏好 L2 读写）。"""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_首页返回聊天页():
    r = client.get("/")
    assert r.status_code == 200 and "售后智能客服" in r.text


def test_静态资源可访问():
    r = client.get("/static/app.js")
    assert r.status_code == 200 and "createApp" in r.text


def test_用户列表():
    r = client.get("/api/users")
    data = r.json()
    assert len(data) == 3 and all(u["name"] for u in data)


def test_档案含主题偏好():
    r = client.get("/api/profile/u1001")
    p = r.json()
    assert p["member_level"] == "钻石会员" and "theme_preference" in p


def test_写主题偏好并回读():
    """主题切换即存 L2（记忆活演示）：写入后立即可读回。"""
    from app.memory.profile_store import ProfileStore

    r = client.post("/api/profile/theme", json={"user_id": "u1001", "theme": "dark"})
    assert "error" not in r.json()
    p = client.get("/api/profile/u1001").json()
    assert p["theme_preference"] == "dark"
    # 还原种子值"深色"（API 白名单只收 light/dark/mall，种子中文值需走 ProfileStore 直写）
    ProfileStore().update("u1001", "theme_preference", "深色")


def test_主题白名单过滤():
    """写入高价值过滤的延伸：非法主题值被拒绝。"""
    r = client.post("/api/profile/theme", json={"user_id": "u1001", "theme": "紫色"})
    assert "error" in r.json()
