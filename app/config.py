"""配置体系：环境变量 + .env 文件（pydantic-settings）。

所有字段均可通过环境变量覆盖，阈值类参数对应 PRD 4.1 / 4.5 的"可配置"要求。
"""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录（app/ 的上一级）：用于计算项目内缓存路径等默认值
PROJECT_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """全局配置。"""

    # ---- 大模型（OpenAI 兼容协议，供应商可切换）----
    llm_base_url: str = "https://api.deepseek.com"  # 主模型供应商：DeepSeek
    llm_api_key: str = ""                            # 从 .env 读取
    llm_model: str = "deepseek-chat"                 # 模型名以官方文档为准，可配
    vision_model: str = ""                           # 视觉模型（供应商待定，留空=未启用）

    # ---- 服务 ----
    host: str = "127.0.0.1"
    port: int = 8000

    # ---- 存储（Redis 走 Docker 部署）----
    redis_url: str = "redis://localhost:6379/0"

    # ---- 漏斗阈值（PRD 4.1：置信度阈值可配置）----
    intent_confidence_threshold: float = 0.6  # 意图置信度低于此值触发澄清
    fallback_rounds: int = 2                  # 连续 N 轮低置信度 → 转人工

    # ---- 转人工触发（PRD 4.5）----
    rag_score_threshold: float = 0.5          # RAG 相似度低于此值 → 转人工

    # ---- Embedding / 模型缓存（下载不走 C 盘，用户要求）----
    # HuggingFace 缓存目录：默认在项目内 H 盘的 .models/hf（C 盘空间紧张）
    hf_home: str = str(PROJECT_ROOT / ".models" / "hf")
    # HF 国内镜像：BGE 等模型下载走 hf-mirror.com，避免 HuggingFace 直连不通
    hf_endpoint: str = "https://hf-mirror.com"
    # C2b 意图示例匹配与 RAG 共用的本地 Embedding 模型（技术选型第 4 节）
    embedding_model: str = "BAAI/bge-small-zh-v1.5"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
