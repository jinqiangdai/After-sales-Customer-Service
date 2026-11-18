"""政策检索接口（RAG 兜底通道，技术选型第 4 节）。

- 检索：BGE 语义召回 top-k 片段，相似度阈值过滤（config.rag_score_threshold，
  低于阈值不返回 → 对应 PRD 4.5 条件 2 的"RAG 低置信"判定依据）；
- 返回：片段列表 [{chunk_id, doc, heading, content, similarity}]——
  来源可追溯，回答可标注"依据哪篇文档哪一节"。
"""
from app.config import settings
from app.core.embedder import embedder
from app.rag.policy_index import PolicyIndex


class Retriever:
    """政策文档检索器。"""

    def __init__(self) -> None:
        self._index = PolicyIndex()

    def retrieve(self, query: str, top_k: int = 3, threshold: float | None = None) -> list[dict]:
        """语义检索 top-k 片段，按相似度阈值过滤（默认读配置）。"""
        threshold = settings.rag_score_threshold if threshold is None else threshold
        res = self._index._col.query(
            query_embeddings=embedder.embed([query]).tolist(),
            n_results=top_k,
            include=["metadatas", "documents", "distances"],
        )
        hits = []
        for i, dist in enumerate(res["distances"][0]):
            sim = 1 - dist  # 余弦空间：相似度 = 1 - 距离
            if sim < threshold:
                continue
            hits.append(
                {
                    "chunk_id": res["ids"][0][i],
                    "doc": res["metadatas"][0][i]["doc"],
                    "heading": res["metadatas"][0][i]["heading"],
                    "content": res["documents"][0][i],
                    "similarity": round(sim, 3),
                }
            )
        return hits
