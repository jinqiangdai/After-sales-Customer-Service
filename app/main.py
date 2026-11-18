"""FastAPI 入口：挂载路由与静态前端。

启动：uvicorn app.main:app --reload
"""
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import chat, profile
from app.config import PROJECT_ROOT, settings

app = FastAPI(title="电商售后智能客服", version="0.1.0")

app.include_router(chat.router)
app.include_router(profile.router)

# 前端静态资源（Vue3 CDN 免构建，技术选型轴 F）
app.mount("/static", StaticFiles(directory=str(PROJECT_ROOT / "app" / "static")), name="static")


@app.get("/")
async def index():
    """聊天页首页。"""
    return FileResponse(PROJECT_ROOT / "app" / "static" / "index.html")


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "model": settings.llm_model}
