"""三层漏斗串联（pipeline，⑥ 串联）：把三层漏斗接成完整的端到端链路。

处理流程：
用户消息
 → C-1 规则层（关键词/正则/状态机）── 命中 → 结构化分派
 → C-2 上下文层（BGE 语义向量匹配）── 命中 → 结构化分派
 → C-3 工具层（LLM + Function Calling）── 意图与执行一步打通
 → 兜底：连续澄清达标转人工 / 质量投诉升级转人工（PRD 4.5）

多轮状态管理（L1）：每轮 读状态 → 处理 → 回写状态（意图/槽位/历史/streak），
set() 自带 TTL 刷新；会话超时（30 分钟无活动）由 Redis TTL 自然过期（PRD 4.4）。

trace 输出：每层记录层名/是否命中/依据/置信度/耗时，
供开发者调试模式的轨迹面板展示（技术选型轴 F，PRD 8 可追溯的可视化）。
"""
import re
import time

from app.config import settings
from app.core.llm_client import llm  # RAG 中置信片段生成用（分层生成，决策 4）
from app.funnel.context_layer import ContextLayer
from app.funnel.rule_layer import RuleLayer
from app.funnel.tool_layer import HANDOFF_REPLY, ToolLayer, build_reply
from app.memory.manager import MemoryManager
from app.memory.session_state import SessionState
from app.rag.retriever import Retriever
from app.tools.executors import apply_return, create_ticket, query_logistics, query_order, query_warranty

# 会话历史保留条数（约 3 轮对话，与工具层 system 上下文一致）
HISTORY_LIMIT = 6

# 品类词 → 品类快查表（与保修政策规则表 WAR-* 对应）：
# 规则层命中"商品参数咨询"且消息含品类词时，直接查表回答，零 LLM 成本；
# 覆盖不到的品类表达由 C-3 工具层的 LLM 语义映射兜底。
CATEGORY_KEYWORDS = [
    ("大家电", ["洗衣机", "冰箱", "空调", "电视"]),
    ("电子产品", ["手机", "平板", "电脑", "笔记本"]),
    ("个护电器", ["电吹风", "电动牙刷", "剃须刀", "水壶", "卷发棒"]),
    ("数码", ["耳机", "音箱", "充电宝", "数据线"]),
    ("服装", ["衣服", "外套", "连衣裙", "裤子", "衬衫"]),
    ("鞋帽", ["鞋子", "运动鞋", "帽子"]),
    ("家居", ["台灯", "收纳", "床品", "窗帘"]),
]


def _init_state() -> dict:
    """新会话的 L1 初始状态。"""
    return {"intent": None, "slots": {}, "history": [], "low_conf_streak": 0}


# 符号清洗（匹配层/理解层分离设计）：规则层与上下文层的匹配用清洗后文本——
# 符号不承载语义、是匹配噪音（如"（没有"清洗为"没有"）；工具层 LLM 用原文
# （信息无损）。只保留中文、英文字母、数字；中文全角数字等边缘情况不在演示范围。
_STRIP_RE = re.compile(r"[^一-龥A-Za-z0-9]")


def _normalize_text(text: str) -> str:
    """去除符号，只保留中文/字母/数字（用于确定性匹配层）。"""
    return _STRIP_RE.sub("", text)


# RAG 分层生成阈值（决策 4）：
# - ≥ 0.7：直接返回片段（零 LLM，附来源标注）
# - 0.6 ~ 0.7：LLM 基于片段生成（防幻觉约束）
# - < 0.6：视为噪声放行给工具层（实测踩坑：歧义句/情绪句与政策文档的
#   弱相似命中会截胡工具层的澄清路径——拦截门槛需高于检索过滤阈值）
RAG_DIRECT_THRESHOLD = 0.7
RAG_INTERCEPT_THRESHOLD = 0.6


class FunnelPipeline:
    """三层漏斗串联入口：/api/chat 与 CLI 调试都走这里。"""

    def __init__(self) -> None:
        # 各层共享的 L1 会话状态（Redis，重启不丢）
        self._sessions = SessionState()
        self._rule = RuleLayer()
        self._context = ContextLayer()
        self._tool = ToolLayer()
        # 四层记忆统一入口（L2 档案 / L3 摘要 / L4 语义案例），CLI 结束会话时调用 summarize
        self.memory = MemoryManager()
        # RAG 兜底检索（技术选型第 4 节：规则优先、RAG 兜底）
        self._rag = Retriever()

    def process(self, session_id: str, text: str, user_id: str | None = None) -> dict:
        """处理一条用户消息，返回 {reply, trace, intent}。"""
        raw_state = self._sessions.get(session_id)
        first_turn = raw_state is None
        # 会话首轮 + 有用户身份：召回记忆（L2 档案/L3 摘要/L4 案例），
        # 背景注入工具层、未完成事项作为开场提醒（记忆的活演示）
        memory = (
            self.memory.get_context(user_id, text)
            if (first_turn and user_id)
            else {"context": None, "pending_note": None}
        )
        state = raw_state or _init_state()

        # 记忆预填槽位（明知故问修复）：提醒里点名了订单号（如"订单 202610080007
        # 退货申请等待商家审核"），直接把它预填进槽位——系统用提醒里的订单继续
        # 服务，不再回头找用户要单号。这正是"记住用户订单"的最后一环。
        if first_turn and memory["pending_note"] and not state["slots"].get("order_id"):
            m = re.search(r"\d{12}", memory["pending_note"])
            if m:
                state["slots"]["order_id"] = m.group(0)

        trace: dict = {}

        # 符号清洗：确定性匹配层（规则/上下文）用清洗文本；理解层（工具层 LLM）用原文
        cleaned = _normalize_text(text)

        # ---- 0. 纯符号/空文本：确定性追问兜底（零 LLM，不流入漏斗）----
        # 符号不承载语义；追问计入 streak，连续达标走统一的转人工出口（条件 1）
        if not cleaned:
            state["low_conf_streak"] += 1
            if state["low_conf_streak"] >= settings.fallback_rounds:
                result = {
                    "matched": True, "layer": "pipeline", "intent": "转人工",
                    "confidence": 1.0, "rule_id": "TOOL-HANDOFF", "slots": {},
                    "next_action": "转人工", "reply": HANDOFF_REPLY,
                }
                state["low_conf_streak"] = 0
            else:
                result = {
                    "matched": True, "layer": "pipeline", "intent": None,
                    "confidence": None, "rule_id": "RULE-EMPTY", "slots": {},
                    "next_action": "澄清追问",
                    "reply": {
                        "type": "text",
                        "content": "抱歉我没太理解您的问题，能再描述一下吗？（比如：查物流、申请退货、咨询保修政策）",
                        "actions": [],
                    },
                }
            trace["rule"] = self._trace_entry(result, 0.0)
            return self._finalize(session_id, state, text, result, trace, user_id, memory["pending_note"])

        # ---- 1. C-1 规则层（全局时效追问 + 关键词 + 槽位填充）----
        t0 = time.perf_counter()
        result = self._rule.process(session_id, cleaned, user_id=user_id)
        trace["rule"] = self._trace_entry(result, time.perf_counter() - t0)
        if result["matched"]:
            result = self._escalation_check(state, result, user_id)
            if "reply" not in result:
                result["reply"] = self._dispatch_reply(result, text, state)
            if result["reply"] is not None:
                return self._finalize(session_id, state, text, result, trace, user_id, memory["pending_note"])
            # dispatch 返回 None：确定性路径答不了（如无品类词的参数咨询）→
            # 跳过上下文层，直接进 RAG 兜底检索
        else:
            # ---- 2. C-2 上下文层（语义向量匹配）----
            t0 = time.perf_counter()
            result = self._context.process(session_id, cleaned)
            trace["context"] = self._trace_entry(result, time.perf_counter() - t0)
            if result["matched"]:
                result = self._escalation_check(state, result, user_id)
                if "reply" not in result:
                    result["reply"] = self._dispatch_reply(result, text, state)
                if result["reply"] is not None:
                    return self._finalize(session_id, state, text, result, trace, user_id, memory["pending_note"])

        # ---- 2.5 RAG 兜底检索（规则优先、RAG 兜底：在付 LLM 费用之前先做本地检索）----
        final = self._rag_step(session_id, state, text, cleaned, trace, user_id, memory["pending_note"])
        if final is not None:
            return final

        # ---- 3. C-3 工具层（LLM + Function Calling，用原文保证信息无损）----
        t0 = time.perf_counter()
        result = self._tool.process(
            session_id, text, history=state["history"], memory_context=memory["context"]
        )
        elapsed = time.perf_counter() - t0

        # ---- 3.5 转人工准入门槛（防御纵深，不依赖 prompt 遵守度）----
        # LLM 单轮"无法判断"不应直接转人工：仅当文本有明确转人工表达、
        # 或 LLM 理由表明情绪激烈/明确要求时才放行 request_human；
        # 否则降级为澄清追问（走 streak 计数，连续达标才由条件 1 转人工）
        if result.get("rule_id") == "TOOL-request_human":
            reason = (result.get("slots") or {}).get("reason", "")
            explicit = any(k in text for k in ("转人工", "人工", "找真人", "真人"))
            justified = "情绪" in reason or "要求" in reason
            if not explicit and not justified:
                result = {
                    "matched": True, "layer": "tool", "intent": None,
                    "confidence": None, "rule_id": "TOOL-CLARIFY", "slots": {},
                    "next_action": "澄清追问",
                    "reply": {
                        "type": "text",
                        "content": "抱歉我没太理解您的问题，能再描述一下吗？（比如：查物流、申请退货、咨询保修政策）",
                        "actions": [],
                    },
                }
        # trace 在下方 streak 处理结束后统一记录（见 3.5 之后注释）

        # ---- 4. 兜底：连续澄清达标 → 转人工（PRD 4.5 条件 1）----
        # 规则/上下文均未命中、LLM 只能澄清追问时计数；任何一层成功命中即清零
        if result["rule_id"] == "TOOL-CLARIFY":
            streak = state["low_conf_streak"] + 1
            if streak >= settings.fallback_rounds:
                # 统一转人工出口：工单与进度话术由 _finalize 统一处理（问题 3 修复）
                result = {
                    "matched": True,
                    "layer": "pipeline",
                    "intent": "转人工",
                    "confidence": 1.0,
                    "rule_id": "TOOL-HANDOFF",
                    "slots": {},
                    "next_action": "转人工",
                    "reply": HANDOFF_REPLY,
                }
                # 转人工后清零 streak，人工接管后的新会话重新计数
                state["low_conf_streak"] = 0
            else:
                state["low_conf_streak"] = streak

        # trace 记录最终结果（缺陷 3 修复）：streak/门槛全部处理完再记录，
        # 保证轨迹面板展示的依据与实际回复一致（此前转人工轮次显示 TOOL-CLARIFY）
        trace["tool"] = self._trace_entry(result, elapsed)

        return self._finalize(session_id, state, text, result, trace, user_id, memory["pending_note"])

    # ------------------------------------------------------------ 内部工具

    def _trace_entry(self, result: dict, elapsed: float) -> dict:
        """每层统一格式的 trace 条目（轨迹面板渲染数据）。"""
        return {
            "layer": result.get("layer"),
            "matched": result.get("matched"),
            "intent": result.get("intent"),
            "rule_id": result.get("rule_id"),
            "confidence": result.get("confidence"),
            "cost_ms": round(elapsed * 1000, 2),
        }

    def _escalation_check(self, state: dict, result: dict, user_id: str | None) -> dict:
        """投诉升级检查（PRD 4.5 条件 4）：质量投诉 + 订单严重问题 → 转人工 + 自动工单。

        判定链：意图=质量投诉 → 槽位里有订单号 → 订单 issue.severity=严重
        （如订单 202610220009 到货即损坏）→ 转人工优先处理并预填工单。
        """
        if result.get("intent") != "质量投诉":
            return result
        order_id = (result.get("slots") or {}).get("order_id") or state["slots"].get("order_id")
        if not order_id:
            return result

        order = query_order(order_id)
        if "error" in order or not order.get("issue") or order["issue"]["severity"] != "严重":
            return result

        desc = order["issue"]["description"]
        content = (
            f"非常抱歉给您带来不便。您反馈的问题：{desc}（严重问题），"
            "已为您转接人工客服优先处理（预计等待 1 分钟）。"
        )
        ticket_id = None
        if user_id:
            # 工单预填：已收集的信息自动带入，避免用户重复描述（PRD 4.5）
            ticket_id = create_ticket(user_id, "质量投诉", desc, order_id)["ticket_id"]
            content += f"\n【工单已创建：{ticket_id}，已收集的信息将同步给人工客服】"

        return {
            "matched": True,
            "layer": result["layer"],
            "intent": "转人工",
            "confidence": 1.0,
            "rule_id": "ESCALATE-001",
            "slots": result.get("slots") or {},
            "next_action": "转人工",
            "reply": {"type": "handoff", "content": content, "actions": []},
            "escalated": True,
            "ticket_id": ticket_id,
        }

    def _dispatch_reply(self, result: dict, text: str, state: dict) -> dict:
        """为规则层/上下文层的命中结果生成回复（工具层已自带 reply，不走这里）。

        「规则优先」的落地：确定性意图直接调用对应 executor + 模板组装
        （与工具层共用 build_reply），规则命中也拿到结构化回复、零 LLM 成本。
        槽位合并：当前消息的槽位 + 会话历史槽位（修复"记得订单号却还要用户重发"）。
        收集投诉要素 / 完整规则引擎判定等动作由后续模块替换本函数中的引导话术。
        """
        intent = result["intent"]
        # 历史槽位合并：本句话没提订单号时，用会话里已收集过的（Bug 1 修复）
        slots = {**(state.get("slots") or {}), **(result.get("slots") or {})}

        # 无意图纯订单号（SM-SLOT + intent=None）：查订单详情 + 按状态定制引导
        if result.get("rule_id") == "SM-SLOT" and not intent:
            data = query_order(slots.get("order_id", ""))
            if "error" in data:
                return {"type": "text", "content": data["error"], "actions": []}
            reply = build_reply("query_order", data)
            # 引导语按订单状态定制（根因 1 修复）：退货中的订单不再列"查询物流/申请退货"
            rr = data.get("return_request")
            if rr and rr.get("state") in ("待商家审核", "等待商家审核"):
                reply["content"] += f"\n您的退货申请正在处理中，如需查询审核进度随时问我。"
            elif data.get("status") == "已退款":
                reply["content"] += "\n该订单已完成退款。"
            else:
                reply["content"] += "\n请问您想查询物流、申请退货还是咨询其他问题？"
            return reply

        if intent == "转人工":
            return HANDOFF_REPLY

        if intent == "查物流":
            if slots.get("order_id") or slots.get("tracking_no"):
                # 订单全景（问题 1 修复）：物流 + 订单状态 + 售后进度合并展示，
                # 用户问"状态"时一次答全，不用二次追问
                data = query_logistics(order_id=slots.get("order_id"), tracking_no=slots.get("tracking_no"))
                if "error" in data:
                    return {"type": "text", "content": data["error"], "actions": []}
                merged = query_order(data["order_id"])
                if "error" not in merged:
                    merged.update({"nodes": data["nodes"], "expected_delivery": data.get("expected_delivery")})
                    return build_reply("order_overview", merged)
                return build_reply("query_logistics", data)
            return {"type": "text", "content": "请提供您的订单号或运单号，我帮您查询物流进度。", "actions": []}

        if intent == "退换货申请":
            if slots.get("order_id"):
                # 完整判定链在业务规则引擎（含品类排除/重复申请 RET-005/时间窗口/运费险），
                # 此前在 pipeline 的手工重复申请检查已移入引擎
                reason = "质量问题" if "质量" in text else "七天无理由"
                data = apply_return(slots["order_id"], reason)
                if "error" in data:
                    return {"type": "text", "content": data["error"], "actions": []}
                return build_reply("apply_return", data)
            return {"type": "text", "content": "请提供您的订单号，我帮您查看退换货资格。", "actions": []}

        if intent == "质量投诉":
            return {"type": "text", "content": "非常抱歉给您带来不好的体验。请补充问题描述（可上传照片），我来为您登记。", "actions": []}

        if intent == "商品参数咨询":
            # 品类词快查表命中 → 直接查保修政策表（WAR-*）；
            # 未命中 → 返回 None：交给 RAG 检索政策文档（配件细则等规则表外的知识）
            for category, words in CATEGORY_KEYWORDS:
                if any(w in text for w in words):
                    data = query_warranty(category)
                    if "error" not in data:
                        return build_reply("query_warranty", data)
            return None

        return {"type": "text", "content": "已收到您的问题，正在为您处理。", "actions": []}

    def _rag_step(self, session_id, state, text, cleaned, trace, user_id, pending_note):
        """RAG 兜底检索一步：命中 → 分层生成并返回最终结果；未命中/生成失败 → None。

        决策 4 分层生成：相似度 ≥ 0.7 直接返回片段（零 LLM + 来源标注）；
        0.5~0.7 走 LLM 基于片段生成（防幻觉约束）；未命中 → 交工具层兜底。
        """
        t0 = time.perf_counter()
        hits = self._rag.retrieve(cleaned)
        elapsed = time.perf_counter() - t0

        if not hits:
            trace["rag"] = self._trace_entry({"matched": False, "layer": "rag"}, elapsed)
            return None

        top_sim = hits[0]["similarity"]
        # 拦截门槛：弱命中（0.5~0.6）是噪声——歧义句/情绪句与政策文档的
        # 表面相似不该截胡工具层的澄清路径
        if top_sim < RAG_INTERCEPT_THRESHOLD:
            trace["rag"] = self._trace_entry({"matched": False, "layer": "rag"}, elapsed)
            return None
        if top_sim >= RAG_DIRECT_THRESHOLD:
            result = {
                "matched": True, "layer": "rag", "intent": "商品参数咨询",
                "confidence": top_sim, "rule_id": f"RAG-{hits[0]['chunk_id']}",
                "slots": {}, "next_action": "检索直返",
                "reply": self._rag_direct_reply(hits),
            }
            trace["rag"] = self._trace_entry(result, elapsed)
            return self._finalize(session_id, state, text, result, trace, user_id, pending_note)

        reply = self._rag_llm_reply(text, hits)
        if reply is not None:
            result = {
                "matched": True, "layer": "rag", "intent": "商品参数咨询",
                "confidence": top_sim, "rule_id": "RAG-LLM",
                "slots": {}, "next_action": "检索生成",
                "reply": reply,
            }
            trace["rag"] = self._trace_entry(result, elapsed)
            return self._finalize(session_id, state, text, result, trace, user_id, pending_note)

        # LLM 生成失败 → 不硬答，交工具层兜底
        trace["rag"] = self._trace_entry({"matched": False, "layer": "rag"}, elapsed)
        return None

    def _rag_direct_reply(self, hits: list[dict]) -> dict:
        """高置信检索直返（决策 4）：直接给原文片段 + 来源标注，零 LLM。"""
        lines = ["根据平台售后政策："]
        for h in hits[:2]:
            lines.append(f"【{h['doc']} · {h['heading']}】\n{h['content']}")
        return {"type": "policy", "content": "\n".join(lines), "actions": []}

    def _rag_llm_reply(self, text: str, hits: list[dict]) -> dict | None:
        """中置信检索生成（决策 4）：LLM 基于片段组织回答，防幻觉约束。

        约束：只根据给定政策内容回答，无法回答时明说——标准 RAG 姿态。
        生成失败返回 None（交工具层兜底，不硬答）。
        """
        context = "\n".join(f"【{h['doc']} · {h['heading']}】{h['content']}" for h in hits[:3])
        prompt = (
            "你是售后客服。请仅根据以下政策内容回答用户问题；"
            "若内容无法回答，请直说'这个问题我需要转人工客服为您确认'。\n\n"
            f"政策内容：\n{context}\n\n用户问题：{text}"
        )
        try:
            answer = llm.chat([{"role": "user", "content": prompt}], temperature=0.2)
            if not answer.strip():
                return None
            return {"type": "text", "content": answer.strip(), "actions": []}
        except Exception:
            return None

    def _handoff_with_ticket(self, user_id: str | None, reason: str, description: str, existing_ticket_id: str | None = None) -> dict:
        """统一转人工执行器（问题 3 修复 + 幂等）：用户明确要求转人工即执行，
        不再重复抱歉话术——直接创建工单 + 输出转接进度。

        幂等（缺陷 2 修复）：同会话已建过工单则复用（existing_ticket_id），
        不重复创建——用户实测"连续两次转人工建了两张单"。
        """
        content = "已为您转接人工客服，预计等待 1 分钟。"
        ticket_id = existing_ticket_id
        if ticket_id is None and user_id:
            ticket_id = create_ticket(user_id, "其他", description, "")["ticket_id"]
        if ticket_id:
            content += f"\n【工单 {ticket_id} 已创建，已收集的信息将同步给人工客服，无需重复描述。】"
        return {
            "matched": True,
            "layer": "pipeline",
            "intent": "转人工",
            "confidence": 1.0,
            "rule_id": "TOOL-HANDOFF",
            "slots": {},
            "next_action": "转人工",
            "reply": {"type": "handoff", "content": content, "actions": []},
            "ticket_id": ticket_id,
            "trace": {"handoff_reason": reason},
        }

    def _finalize(
        self,
        session_id: str,
        state: dict,
        text: str,
        result: dict,
        trace: dict,
        user_id: str | None,
        pending_note: str | None = None,
    ) -> dict:
        """收尾处理：转人工统一执行（问题 3）→ 开场提醒前置 → 回写状态。

        任何出口产生 handoff 型回复且尚未创建工单（非投诉升级路径）时，
        统一走 _handoff_with_ticket：创建工单 + 进度话术；
        投诉升级（escalated=True）自带工单与优先处理话术，不重复转换。
        会话首轮且用户有未完成事项时，把提醒语前置到回复开头（记忆活演示）。
        """
        if (result.get("reply") or {}).get("type") == "handoff" and not result.get("escalated"):
            reason = (result.get("trace") or {}).get("handoff_reason", "用户要求转人工")
            # 转人工幂等（缺陷 2 修复）：同会话复用已有工单号，不重复创建
            result = self._handoff_with_ticket(
                user_id, reason, f"用户消息：{text}",
                existing_ticket_id=state.get("handoff_ticket_id"),
            )
        # 记录工单号到会话状态（投诉升级路径的工单同样记录，保证后续复用）
        if result.get("ticket_id"):
            state["handoff_ticket_id"] = result["ticket_id"]

        if pending_note and result.get("reply"):
            # 浅拷贝避免改动共享的 HANDOFF_REPLY 等常量对象
            result = dict(result)
            reply = dict(result["reply"])
            reply["content"] = pending_note + "\n" + reply["content"]
            result["reply"] = reply

        return self._finish(session_id, state, text, result, trace)

    def _finish(self, session_id: str, state: dict, text: str, result: dict, trace: dict) -> dict:
        """回写 L1 状态并组装最终返回（reply + trace）。"""
        # 意图更新：识别出新意图才覆盖（澄清追问时保留旧意图，状态机可继续工作）
        if result.get("intent"):
            state["intent"] = result["intent"]
        # 槽位合并：规则层提取的订单号等与已有槽位并集
        state["slots"].update(result.get("slots") or {})
        # 非澄清路径命中 → streak 清零（澄清/纯符号追问的累加已在 process 中处理；
        # 闲聊 RULE-CHAT 是正常对话，不计也不清零——保持现状）
        if result.get("rule_id") not in ("TOOL-CLARIFY", "RULE-EMPTY", "RULE-CHAT"):
            state["low_conf_streak"] = 0
        # 历史追加：用户消息 + 助手回复，裁剪到 HISTORY_LIMIT
        reply_text = result["reply"]["content"]
        state["history"].append({"role": "user", "content": text})
        state["history"].append({"role": "assistant", "content": reply_text})
        state["history"] = state["history"][-HISTORY_LIMIT:]

        # set() 写入自带 TTL 刷新（30 分钟无活动过期）
        self._sessions.set(session_id, state)

        trace["state"] = {"intent": state["intent"], "streak": state["low_conf_streak"]}
        return {"reply": result["reply"], "trace": trace, "intent": state["intent"]}
