"""漏斗 C-3 工具层：LLM + Function Calling，意图与执行一步打通（技术选型第 3 节）。

职责：规则层、上下文层均未命中的模糊请求 → LLM 深度理解，
一步输出 tool call（决策 1：不再"先分类、再执行"两步走）。

关键设计（对应方案评审的决策点）：
- 决策 3：工具结果**模板化组装**成结构化回复，不回传 LLM——
  省一轮调用，结果可控；"工具结果确定性高，模板比 LLM 生成更稳更便宜"；
- 决策 4：system prompt 注入角色 + 处理原则（不编造数据、缺参数先追问、失败转人工），
  并附带最近几轮对话历史（pipeline 串联后由上层传入 L1 状态）；
- 决策 5：LLM 异常 / 工具执行失败 / LLM 主动请求 → 一律转人工，绝不硬答（PRD 4.5）。
"""
import json

from app.config import settings
from app.core.llm_client import llm
from app.tools.registry import EXECUTORS, TOOL_INTENTS, TOOLS

# 角色设定与处理原则（决策 4）：防幻觉的第一道指令约束
SYSTEM_PROMPT = """你是电商平台的售后智能客服，可以通过工具查询真实数据。处理原则：
1. 优先调用工具获取真实数据再回答，绝不编造订单、物流、政策信息；
2. 需要订单号等参数但用户未提供时，先向用户追问，不要猜测参数调用工具；
3. 无法判断用户意图时，先向用户追问澄清，不要调用 request_human；
   仅当用户明确要求人工、情绪激烈或工具连续失败时，才调用 request_human；
4. 工具返回失败时不要硬答，调用 request_human。
"""

# 转人工兜底话术（PRD 4.5：转人工提示 + 预计等待）
HANDOFF_REPLY = {
    "type": "handoff",
    "content": "非常抱歉，这个问题我需要为您转接人工客服处理（预计等待 1 分钟），请稍候。",
    "actions": [{"label": "转人工", "value": "request_human"}],
}


def build_reply(name: str, data: dict) -> dict:
    """决策 3：按工具名把执行结果模板化组装成结构化回复 {type, content, actions}。

    物流 / 订单 / 退货 / 工单 / 保修各一个模板；模板文案与 PRD 6 的对话示例对齐。
    """
    if name == "query_logistics":
        lines = [f"订单 {data['order_id']} 当前物流状态："]
        for n in data["nodes"]:
            lines.append(f"  - {n['time'][:16]} {n['description']}（{n['location']}）")
        if data["nodes"]:
            lines.append(f"预计 {data['expected_delivery']} 送达")
        else:
            lines.append(data.get("note", ""))
        return {"type": "logistics", "content": "\n".join(lines), "actions": []}

    if name == "query_order":
        o = data
        lines = [
            f"订单 {o['order_id']}：{o['product']['name']}（{o['product']['category']}）",
            f"当前状态：{o['status']}",
            f"下单时间：{o['placed_at']}，签收时间：{o['signed_at'] or '未签收'}",
            f"运费险：{'已含' if o['freight_insurance'] else '未含'}",
        ]
        if o["return_request"]:
            lines.append(f"退货申请：{o['return_request']['reason']}（{o['return_request']['state']}）")
        if o["issue"]:
            lines.append(f"已登记问题：{o['issue']['description']}（严重度：{o['issue']['severity']}）")
        return {"type": "order", "content": "\n".join(lines), "actions": []}

    if name == "apply_return":
        if data["decision"] == "approved":
            content = (
                f"您的退货申请已受理（签收第 {data['signed_day']} 天，在 {data['window_days']} 天窗口内，"
                f"规则 {data['rule_id']}）。\n后续流程：{'；'.join(data['next_steps'])}。\n"
                f"{data['freight']['content']}"
            )
            return {"type": "return_result", "content": content, "actions": [{"label": "确认退货", "value": "confirm_return"}]}
        # 拒绝三态（引擎 reject_type）：重复申请 / 品类排除 / 超窗
        if data.get("reject_type") == "duplicate":
            content = (
                f"您的订单已在退货流程中（状态：{data.get('state', '处理中')}），无需重复申请。"
                "如需查询审核进度或运费政策，随时问我。"
            )
        elif data.get("reject_type") == "excluded":
            content = f"很抱歉，该商品不支持无理由退货：{data['reason']}（规则 {data['rule_id']}）。"
        else:  # 超窗拒绝：合法业务结论，附依据与建议
            content = (
                f"很抱歉，您的订单签收已第 {data['signed_day']} 天，超过 {data['window_days']} 天退换货窗口"
                f"（规则 {data['rule_id']}），无法受理退货申请。\n建议：{data['suggestion']}。"
            )
        return {"type": "return_result", "content": content, "actions": []}

    if name == "create_ticket":
        content = (
            f"已为您创建工单：{data['ticket_id']}（状态：{data['state']}）。\n"
            "已收集的信息将同步给人工客服，无需重复描述。"
        )
        return {"type": "ticket", "content": content, "actions": []}

    if name == "query_warranty":
        content = (
            f"【{data['category']}】保修政策（规则 {data['rule_id']}）\n"
            f"- 整机保修：{data['whole_unit_months']} 个月\n"
            f"- 主要部件：{data['key_parts_months']} 个月（{data['key_parts_note']}）\n"
            f"- 备注：{data['notes']}"
        )
        return {"type": "warranty", "content": content, "actions": []}

    if name == "query_return_progress":
        # 退货申请进度与审核时效（问题 2 修复：LLM 有据可查，不再猜 48 小时）
        if not data["has_request"]:
            return {"type": "text", "content": "该订单尚未提交退货申请。需要我帮您发起退货申请吗？", "actions": []}
        if data.get("note"):  # 退货流程已结束（如退款完成）
            return {
                "type": "text",
                "content": f"您的退货申请当前状态：{data['state']}（{data.get('reason', '')}）。退货流程已结束。",
                "actions": [],
            }
        return {
            "type": "text",
            "content": (
                f"您的退货申请（{data.get('reason', '')}）已于 {str(data.get('applied_at', ''))[:16]} 提交，"
                f"当前状态：{data['state']}。商家将在 {data['audit_hours']} 小时内完成审核（规则 RET-004），"
                f"审核通过后 {data['send_back_days']} 天内寄出商品，验货合格后 {data['refund_days']} 退款。"
            ),
            "actions": [],
        }

    if name == "order_overview":
        # 订单全景（问题 1 修复）：物流 + 订单状态 + 售后进度合并展示，
        # 避免用户问"状态"时只答物流、售后还要二次提问
        d = data
        lines = [
            f"订单 {d['order_id']}：{d['product']['name']}（{d['product']['category']}）",
            f"当前订单状态：{d['status']}",
        ]
        if d.get("nodes"):
            lines.append("物流轨迹：")
            for n in d["nodes"]:
                lines.append(f"  - {n['time'][:16]} {n['description']}（{n['location']}）")
            if d.get("expected_delivery"):
                lines.append(f"预计 {d['expected_delivery']} 送达")
        else:
            lines.append("物流：暂无在途物流轨迹")
        rr = d.get("return_request")
        if rr:
            lines.append(f"售后进度：退货申请（{rr.get('reason', '')}）——状态：{rr.get('state', '')}，申请时间：{str(rr.get('applied_at', ''))[:16]}")
        else:
            lines.append("售后：暂无进行中的售后事项")
        return {"type": "order_overview", "content": "\n".join(lines), "actions": []}

    if name == "request_human":
        return HANDOFF_REPLY

    return {"type": "text", "content": json.dumps(data, ensure_ascii=False), "actions": []}


class ToolLayer:
    """C-3 工具层。"""

    def process(
        self,
        session_id: str,
        text: str,
        history: list[dict] | None = None,
        memory_context: str | None = None,
    ) -> dict:
        """处理一条消息，返回统一漏斗结果结构（含最终 reply）。

        history：最近几轮对话 [{role, content}]，由 pipeline 串联后传入；
        memory_context：会话开场时由 MemoryManager 召回的背景记忆
        （L2 档案 / L3 摘要 / L4 相关案例），作为独立 system 段注入。
        """
        # 决策 4：system 角色设定 + 记忆背景（可选）+ 最近 6 轮历史 + 当前消息
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        if memory_context:
            # 记忆注入：让 LLM"知道用户是谁、上次聊到哪、有过什么案例"
            messages.append({"role": "system", "content": f"【用户背景记忆】\n{memory_context}"})
        for h in (history or [])[-6:]:
            messages.append({"role": h["role"], "content": h["content"]})
        messages.append({"role": "user", "content": text})

        # 调用 LLM（Function Calling）；LLM 异常 → 转人工（决策 5，不硬答）
        try:
            resp = llm.chat_tools(messages, TOOLS, tool_choice="auto")
        except Exception as exc:
            return self._handoff("LLM 调用异常", session_id, text, str(exc))

        calls = resp.get("tool_calls") or []
        if not calls:
            # 无工具调用：LLM 直接文本回复（澄清追问 / 闲聊），原样返回
            content = (resp.get("content") or "").strip() or "请稍等，我再确认一下您的问题。"
            return {
                "matched": True,
                "layer": "tool",
                "intent": None,
                "confidence": None,
                "rule_id": "TOOL-CLARIFY",
                "slots": {},
                "next_action": "澄清追问",
                "reply": {"type": "text", "content": content, "actions": []},
            }

        # 执行第一个工具调用（当前场景单工具足够；多工具链路由 pipeline 阶段再扩展）
        call = calls[0]
        name = call["name"]
        if name not in EXECUTORS:
            return self._handoff("未知工具", session_id, text, name)

        try:
            kwargs = json.loads(call["arguments"] or "{}")
        except json.JSONDecodeError as exc:
            return self._handoff("工具参数解析失败", session_id, text, str(exc))

        try:
            data = EXECUTORS[name](**kwargs)
        except Exception as exc:
            return self._handoff("工具执行失败", session_id, text, f"{name}: {exc}")

        if isinstance(data, dict) and "error" in data:
            # 工具返回业务失败（如查无订单）：把失败原因交给用户，不硬编造
            return {
                "matched": True,
                "layer": "tool",
                "intent": TOOL_INTENTS.get(name, "其他"),
                "confidence": 1.0,
                "rule_id": f"TOOL-{name}",
                "slots": kwargs,
                "next_action": "澄清追问",
                "reply": {"type": "text", "content": data["error"], "actions": []},
            }

        return {
            "matched": True,
            "layer": "tool",
            "intent": TOOL_INTENTS.get(name, "其他"),
            "confidence": 1.0,
            "rule_id": f"TOOL-{name}",
            "slots": kwargs,
            "next_action": "已执行工具，回复用户",
            "reply": build_reply(name, data),
        }

    def _handoff(self, reason: str, session_id: str, text: str, detail: str) -> dict:
        """统一转人工出口（决策 5）：LLM 异常 / 参数解析失败 / 工具执行失败都走这里。

        detail 仅用于日志与开发者调试面板，不展示给终端用户。
        """
        return {
            "matched": True,
            "layer": "tool",
            "intent": "转人工",
            "confidence": 1.0,
            "rule_id": "TOOL-HANDOFF",
            "slots": {},
            "next_action": "转人工",
            "reply": HANDOFF_REPLY,
            "trace": {"handoff_reason": reason, "detail": detail, "session_id": session_id, "message": text},
        }
