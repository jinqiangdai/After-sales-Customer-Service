"""聊天接口：接入三层漏斗 pipeline（⑥ 串联，替换骨架占位）。

处理流程：pipeline 内部读 L1 状态 → 三层漏斗 → 回写状态，
这里只做请求/响应的映射。trace 供开发者调试模式的轨迹面板展示（技术选型轴 F）。
"""
from fastapi import APIRouter

from app.core.schemas import ChatRequest, ChatResponse
from app.funnel.pipeline import FunnelPipeline

router = APIRouter(prefix="/api", tags=["chat"])

# 全局单例：所有会话共用同一 pipeline（各会话状态按 session_id 隔离在 Redis）
pipeline = FunnelPipeline()


@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    result = pipeline.process(req.session_id, req.message.content, user_id=req.user_id)
    return ChatResponse(reply=result["reply"], trace=result["trace"])
