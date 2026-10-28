"""FastAPI 入口：挂载路由。

启动：uvicorn app.main:app --reload
"""
from fastapi import FastAPI

from app.api import chat
from app.config import settings

app = FastAPI(title="电商售后智能客服", version="0.1.0")

app.include_router(chat.router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "model": settings.llm_model}
