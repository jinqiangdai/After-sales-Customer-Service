"""政策文档索引构建（RAG 兜底路径的数据基础，技术选型第 4 节）。

- 文档：data/docs/ 下 11 篇政策文档（非结构化知识，规则表覆盖不到的细则）；
- 切分（决策 1）：按 Markdown 标题（##）切分——政策文档天然有章节结构，
  每块带文档名 + 章节标题，检索结果可追溯"哪篇文档哪一节"；
- 向量化入库：Chroma collection "policy_docs"（与 L4 语义记忆同一基础设施，
  H 盘 .models/chroma），启动时幂等构建（已入库则跳过）。

设计说明：embedding 文本带"文档名 - 标题"前缀（标题参与向量，帮助命中），
但返回给用户的 documents 只存正文（展示干净，来源放 metadata）。
"""
import re

import chromadb

from app.config import PROJECT_ROOT
from app.core.embedder import embedder

DOCS_DIR = PROJECT_ROOT / "data" / "docs"
CHROMA_DIR = PROJECT_ROOT / ".models" / "chroma"
COLLECTION_NAME = "policy_docs"


def split_by_heading(md_text: str) -> list[dict]:
    """按 Markdown 标题（##）切分：返回 [{heading, content}]。

    标题前的引言段落归入"概述"块；空内容块跳过。
    """
    parts = re.split(r"^##\s+(.+)$", md_text, flags=re.MULTILINE)
    chunks = []
    # parts 结构：[引言, 标题1, 内容1, 标题2, 内容2, ...]
    if parts[0].strip():
        chunks.append({"heading": "概述", "content": parts[0].strip()})
    for i in range(1, len(parts), 2):
        heading = parts[i].strip()
        content = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if content:
            chunks.append({"heading": heading, "content": content})
    return chunks


class PolicyIndex:
    """政策文档向量索引（启动时幂等构建）。"""

    def __init__(self) -> None:
        self._client = chromadb.PersistentClient(path=str(CHROMA_DIR))
        self._col = self._client.get_or_create_collection(
            COLLECTION_NAME, metadata={"hnsw:space": "cosine"}
        )
        self._build()

    def _build(self) -> None:
        """幂等构建：已入库则跳过（文档内容更新后需删除 collection 重建）。"""
        if self._col.count() > 0:
            return
        ids, embed_texts, documents, metadatas = [], [], [], []
        for doc_path in sorted(DOCS_DIR.glob("*.md")):
            doc_name = doc_path.stem  # 如 "01-售后总则"
            md = doc_path.read_text(encoding="utf-8")
            for idx, chunk in enumerate(split_by_heading(md)):
                ids.append(f"{doc_path.stem}::{idx}")
                # embedding 文本带来源前缀（标题参与向量化，帮助语义命中）
                embed_texts.append(f"{doc_name} - {chunk['heading']}：{chunk['content']}")
                documents.append(chunk["content"])
                metadatas.append({"doc": doc_name, "heading": chunk["heading"]})
        if ids:
            self._col.add(
                ids=ids,
                embeddings=embedder.embed(embed_texts).tolist(),
                documents=documents,
                metadatas=metadatas,
            )

    @property
    def count(self) -> int:
        return self._col.count()
