"""核心数据结构：消息与请求/响应模型。

设计原则：消息支持文本与图片两种形态（PRD 4.6 图片分流）。
图片消息 content_type="image"，image_url 指向本地附件地址。
"""
from pydantic import BaseModel, Field


class ChatMessage(BaseModel):
    role: str = Field(description="user / assistant / system")
    content: str = Field(description="文本内容；纯图片消息时可为空")
    content_type: str = Field(default="text", description="text / image")
    image_url: str | None = Field(default=None, description="图片附件本地地址")


class ChatRequest(BaseModel):
    session_id: str = Field(description="会话ID，多轮对话与 L1 记忆的键")
    user_id: str | None = Field(default=None, description="用户ID，L2 档案的键")
    message: ChatMessage


class ChatResponse(BaseModel):
    reply: dict = Field(description="结构化回复：{type, content, actions}，对应 PRD 4.3 输出格式")
    trace: dict | None = Field(default=None, description="处理轨迹（开发者调试模式可见）")
