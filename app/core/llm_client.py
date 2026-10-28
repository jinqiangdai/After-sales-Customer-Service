"""统一 LLM 客户端（技术选型第 2 节）。

所有 LLM 调用走此模块：OpenAI 兼容协议 + base_url 可配置，
实现供应商解耦（DeepSeek / 通义千问 / 智谱 GLM 切换只改配置）。

视觉模型扩展（技术选型第 8 节）：图片消息路由到视觉模型时，
通过 `use_model` 参数切换，如 use_model=settings.vision_model。
"""
from openai import OpenAI

from app.config import settings


class LLMClient:
    """OpenAI 兼容协议的 LLM 客户端封装。"""

    def __init__(self) -> None:
        # API Key 未配置时用占位符，保证应用可启动；实际调用会得到明确的 401 错误
        self._client = OpenAI(
            api_key=settings.llm_api_key or "sk-not-configured",
            base_url=settings.llm_base_url,
        )

    def chat(
        self,
        messages: list[dict],
        use_model: str | None = None,
        temperature: float = 0.3,
    ) -> str:
        """普通对话：返回文本回复。"""
        resp = self._client.chat.completions.create(
            model=use_model or settings.llm_model,
            messages=messages,
            temperature=temperature,
        )
        return resp.choices[0].message.content or ""

    def chat_json(
        self,
        messages: list[dict],
        use_model: str | None = None,
        temperature: float = 0.1,
    ) -> str:
        """结构化输出：要求模型返回纯 JSON 字符串（意图识别等场景用）。"""
        resp = self._client.chat.completions.create(
            model=use_model or settings.llm_model,
            messages=messages,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        return resp.choices[0].message.content or "{}"

    def chat_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        tool_choice: str = "auto",
        temperature: float = 0.1,
    ) -> dict:
        """Function Calling 调用（C-3 工具层用，技术选型第 3 节「意图与执行打通」）。

        返回统一结构：{"content": 文本内容或 None, "tool_calls": [{"name", "arguments"}]}，
        arguments 为 JSON 字符串，由调用方解析后传给 executor。
        """
        resp = self._client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            temperature=temperature,
        )
        msg = resp.choices[0].message
        calls = [
            {"name": c.function.name, "arguments": c.function.arguments or "{}"}
            for c in (msg.tool_calls or [])
        ]
        return {"content": msg.content, "tool_calls": calls}


# 全局单例：各模块统一复用
llm = LLMClient()
