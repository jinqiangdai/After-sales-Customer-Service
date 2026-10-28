"""漏斗 C-2 上下文层（C2b：语义向量匹配）。

职责（技术选型第 3 节）：规则层未命中的常规表达，用意图示例库 + BGE 语义向量
匹配兜住大头。特性：本地推理、零 API 成本、10~100ms。

关键设计：
1. 示例库与规则层互补——示例专收规则关键词覆盖不到的常规表达（由测试守护约定）；
2. 置信度标定——余弦相似度不是概率，conf = top1 相似度，且要求 top1−top2 > MARGIN
   （差距小说明语义模糊，宁可放行交给更强的 C-3 工具层，不猜）；
3. 全量结构化日志——每条请求落 JSONL（data/logs/intent_log.jsonl），含 human_label
   预留字段，人工修正后即为 C2a 微调的标注集种子（技术选型第 3 节「日志写清楚」要求）。
"""
import json
import time
from pathlib import Path

import numpy as np

from app.config import settings
from app.core.embedder import embedder  # 与 RAG 共用的共享基础设施（轴 D）
from app.funnel.actions import NEXT_ACTIONS  # 意图 → 下一步动作（与规则层共用）

# top1 与 top2 相似度的最小差距：低于此值视为语义模糊（决策 4）
MARGIN = 0.05

# 数据文件路径：示例库与日志（日志含用户消息，已 gitignore，不进仓库）
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_FILE = _PROJECT_ROOT / "data" / "intent_examples.json"
LOG_FILE = _PROJECT_ROOT / "data" / "logs" / "intent_log.jsonl"


class ContextLayer:
    """C-2 上下文层。"""

    def __init__(self) -> None:
        raw = json.loads(EXAMPLES_FILE.read_text(encoding="utf-8"))
        self._example_ids = [e["id"] for e in raw["examples"]]
        self._texts = [e["text"] for e in raw["examples"]]
        self._intents = [e["intent"] for e in raw["examples"]]
        # 启动时一次性向量化示例库（几十条，秒级完成，之后零成本复用）
        self._example_vecs = embedder.embed(self._texts)

    def process(self, session_id: str, text: str) -> dict:
        """处理一条消息，返回统一漏斗结果结构（三层输出同构）。"""
        # 1. 当前消息向量化（embedder 输出已归一化，点积即余弦相似度）
        q_vec = embedder.embed([text])
        sims = self._example_vecs @ q_vec[0]

        # 2. 取相似度最高的两个示例（top2 用于模糊度判断）
        order = np.argsort(-sims)
        top1_idx, top2_idx = int(order[0]), int(order[1])
        top1_sim, top2_sim = float(sims[top1_idx]), float(sims[top2_idx])
        intent = self._intents[top1_idx]

        # 3. 置信度标定：相似度超阈值 且 top1/top2 差距明显才算命中；
        #    否则放行到 C-3 工具层——宁可不答，不猜
        matched = (
            top1_sim >= settings.intent_confidence_threshold
            and (top1_sim - top2_sim) > MARGIN
        )

        result = {
            "matched": matched,
            "layer": "context",
            "intent": intent,
            "confidence": round(top1_sim, 4),
            # 依据 = 命中的示例句 ID（可追溯：为什么判定为这个意图）
            "rule_id": f"C2B-{self._example_ids[top1_idx]}",
            "slots": {},
            "next_action": NEXT_ACTIONS[intent] if matched else None,
        }

        # 4. 结构化日志（无论命中与否都记录，作为 C2a 标注集种子）
        self._log(session_id, text, intent, top1_sim, top2_sim, matched)
        return result

    def _log(
        self,
        session_id: str,
        text: str,
        intent: str,
        top1_sim: float,
        top2_sim: float,
        matched: bool,
    ) -> None:
        """追加一条 JSONL 请求日志。

        human_label 预留字段：人工修正后填真实意图，这份日志即成为标注集——
        这就是「先 C2b 后 C2a」演进路线的数据积累环节。
        """
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "session_id": session_id,
            "message": text,
            "predict_intent": intent,
            "top1_sim": round(top1_sim, 4),
            "top2_sim": round(top2_sim, 4),
            "matched": matched,
            "human_label": None,  # 人工修正字段：填真实意图后即为标注数据
        }
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
