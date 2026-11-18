"""用户档案接口：用户身份模拟器与主题偏好的对外读写（L2 档案的前端入口）。

- GET /api/users：模拟用户列表（前端用户模拟器数据源）；
- GET /api/profile/{user_id}：档案详情（含主题偏好，进入页面恢复主题）；
- POST /api/profile/theme：写主题偏好——走 ProfileStore（双时间历史 + 字段策略），
  主题切换本身是四层记忆的活演示（偏好存 L2，下次自动恢复）。
"""
from fastapi import APIRouter
from pydantic import BaseModel

from app.memory.profile_store import ProfileStore
from app.rules import data_access as da

router = APIRouter(prefix="/api", tags=["profile"])

# 模块级单例：与 pipeline 内的 ProfileStore 共用同一 Redis 数据
profiles = ProfileStore()

# 主题取值白名单（与前端三套主题对应；写入高价值过滤的延伸）
THEMES = ("light", "dark", "mall")


class ThemeRequest(BaseModel):
    user_id: str
    theme: str


@router.get("/users")
async def list_users() -> list:
    """模拟用户列表（用户身份模拟器数据源）。"""
    users = da.load_data("users.json")
    return [
        {"user_id": u["user_id"], "name": u["name"], "member_level": u["member_level"]}
        for u in users
    ]


@router.get("/profile/{user_id}")
async def get_profile(user_id: str) -> dict:
    """档案详情（含主题偏好）。"""
    return profiles.get(user_id) or {}


@router.post("/profile/theme")
async def set_theme(req: ThemeRequest) -> dict:
    """写主题偏好（ProfileStore：白名单 + 双时间历史 + 字段策略）。"""
    if req.theme not in THEMES:
        return {"error": f"不支持的主题「{req.theme}」，可选：{', '.join(THEMES)}"}
    return profiles.update(req.user_id, "theme_preference", req.theme)
