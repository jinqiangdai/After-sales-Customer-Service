"""文本向量化封装（BGE 本地 Embedding）——C2b 意图示例匹配与 RAG 共用的共享基础设施。

对应技术选型第 4 节：本地 BGE Embedding（bge-small-zh-v1.5，512 维）。
- 下载走 HF-Mirror 国内镜像（HuggingFace 直连不通）；
- 缓存目录在项目内 H 盘 .models/hf（用户要求：下载不走 C 盘，C 盘仅剩 14G）。

注意：必须在导入 sentence_transformers 之前设置 HF_HOME / HF_ENDPOINT
环境变量（库在初始化时读取），因此本模块在 import 语句之前完成配置。
"""
import os

from app.config import settings

# 先于 sentence_transformers 导入设置环境变量（见模块 docstring 的说明）
os.environ.setdefault("HF_HOME", settings.hf_home)
os.environ.setdefault("HF_ENDPOINT", settings.hf_endpoint)

import numpy as np
from sentence_transformers import SentenceTransformer


class Embedder:
    """BGE 模型加载与向量化。

    - 单例加载：模型约 100MB，加载 1~2 秒，只加载一次，之后纯内存复用；
    - normalize_embeddings=True：输出单位向量，点积即余弦相似度——
      后续 C2b 与 RAG 的相似度计算都基于这个前提。
    """

    def __init__(self) -> None:
        self._model = SentenceTransformer(settings.embedding_model)
        # ST 6.x 起 get_sentence_embedding_dimension 更名为 get_embedding_dimension
        self._dim = self._model.get_embedding_dimension()

    @property
    def dim(self) -> int:
        """向量维度（bge-small-zh-v1.5 为 512）。"""
        return self._dim

    def embed(self, texts: list[str]) -> np.ndarray:
        """批量向量化，返回 shape=(n, dim) 的 float32 数组（已归一化）。"""
        return np.asarray(
            self._model.encode(texts, normalize_embeddings=True),
            dtype=np.float32,
        )


# 全局单例：C2b 上下文层与 RAG 检索共用同一个模型实例（避免重复加载）
embedder = Embedder()
