"""聊天接口。

骨架阶段：仅挂载路由并返回占位回复；
三层漏斗 pipeline（规则层 → 上下文层 → 工具层）在 M3 后续接入。
"""
from fastapi import APIRouter

from app.core.schemas import ChatRequest, ChatResponse

router = APIRouter(prefix="/api", tags=["chat"])


@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    # TODO(M3): 接入三层漏斗 pipeline，替换占位逻辑
    return ChatResponse(
        reply={
            "type": "text",
            "content": f"[骨架占位] 收到消息：{req.message.content}（pipeline 开发中）",
            "actions": [],
        },
        trace={"stage": "skeleton"},
    )
