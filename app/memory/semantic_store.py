"""L4 长期语义记忆（Chroma 向量索引 + 元数据，技术选型第 5 节）。

- 数据：历史工单案例（history_cases.json 种子），后续案例/工单结案后沉淀；
- 检索：复用 BGE embedder 语义召回（余弦空间），相似度阈值过滤（规则 3 召回相关性）；
- 双时间：happened_at（valid_time 事件发生时间）/ recorded_at（transaction_time
  系统记录时间）存元数据，召回结果可追溯"何时发生、何时记录"。
"""
import time

import chromadb

from app.config import PROJECT_ROOT
from app.core.embedder import embedder  # 与 RAG 共用的共享基础设施（轴 D）
from app.rules import data_access as da

# 持久化目录：H 盘项目内（用户要求数据不走 C 盘），.gitignore 已排除
CHROMA_DIR = PROJECT_ROOT / ".models" / "chroma"
COLLECTION_NAME = "long_term_memory"
RECALL_THRESHOLD = 0.5  # 召回相关性阈值（规则 3）：低于此相似度不召回


class SemanticStore:
    """L4 长期语义记忆读写与召回。"""

    def __init__(self) -> None:
        self._client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        # 余弦空间：距离 d 与相似度换算为 sim = 1 - d
        self._col = self._client.get_or_create_collection(
            COLLECTION_NAME, metadata={"hnsw:space": "cosine"}
        )
        self._seed()

    def _seed(self) -> None:
        """把 history_cases.json 种子案例向量化入库（幂等：已入库则跳过）。"""
        if self._col.count() > 0:
            return
        cases = da.load_data("history_cases.json")
        texts = [c["summary"] + " " + c["result"] for c in cases]
        self._col.add(
            ids=[c["case_id"] for c in cases],
            embeddings=embedder.embed(texts).tolist(),
            documents=texts,
            metadatas=[
                {
                    "user_id": c["user_id"],
                    "type": c["type"],
                    "product": c["product"],
                    "happened_at": c["happened_at"],      # valid_time
                    "recorded_at": c["recorded_at"],      # transaction_time
                }
                for c in cases
            ],
        )

    def recall(self, user_id: str, query: str, top_k: int = 2, threshold: float = RECALL_THRESHOLD) -> list:
        """语义召回（规则 3）：按用户过滤 + 相似度阈值，返回相关历史案例。"""
        res = self._col.query(
            query_embeddings=embedder.embed([query]).tolist(),
            n_results=top_k,
            where={"user_id": user_id},
            include=["metadatas", "documents", "distances"],
        )
        hits = []
        for i, dist in enumerate(res["distances"][0]):
            sim = 1 - dist  # 余弦空间相似度
            if sim < threshold:
                continue
            hits.append(
                {
                    "case_id": res["ids"][0][i],
                    "metadata": res["metadatas"][0][i],
                    "document": res["documents"][0][i],
                    "similarity": round(sim, 3),
                }
            )
        return hits

    def add(self, user_id: str, type_: str, product: str, summary: str, result: str) -> dict:
        """沉淀新案例（工单结案后写入），双时间自动记录。"""
        case_id = f"CASE-NEW-{int(time.time())}"
        text = summary + " " + result
        self._col.add(
            ids=[case_id],
            embeddings=embedder.embed([text]).tolist(),
            documents=[text],
            metadatas=[
                {
                    "user_id": user_id,
                    "type": type_,
                    "product": product,
                    "happened_at": time.strftime("%Y-%m-%d %H:%M:%S"),   # valid_time
                    "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),   # transaction_time
                }
            ],
        )
        return {"case_id": case_id}

    def delete_user(self, user_id: str) -> None:
        """删除该用户的全部案例（级联删除合规，规则 4）。"""
        self._col.delete(where={"user_id": user_id})
