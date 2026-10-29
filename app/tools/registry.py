"""工具集定义：C-3 工具层 Function Calling 的 schema 与注册表。

对应技术选型第 3 节 C-3：LLM 一步输出 tool call，意图与执行打通。
schema 为 OpenAI 兼容格式（DeepSeek / Qwen / GLM 通用）；
执行函数在 executors.py，注册表按 name 建立映射。

设计说明：工具粒度对齐 PRD 业务动作——查物流 / 查订单 / 发起退货 / 创建工单 /
查保修政策，外加 request_human 作为 LLM 主动请求转人工的显式通道（决策 2）。
"""
from app.tools import executors

TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "query_logistics",
            "description": "查询订单的物流轨迹与当前状态。用户问'到哪了''什么时候送到'时使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "12 位订单号"},
                    "tracking_no": {"type": "string", "description": "快递运单号（如 SF 开头）"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_order",
            "description": "查询订单详情：商品、下单/签收时间、当前状态、状态轨迹（含退货申请信息）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "12 位订单号"},
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_return",
            "description": "为用户发起退货申请。系统会校验时间窗口（七天无理由 / 质量问题），并返回是否受理。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "12 位订单号"},
                    "reason": {
                        "type": "string",
                        "description": "退货原因，取值为：七天无理由 / 尺码不合适 / 质量问题 / 其他",
                    },
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "创建人工客服工单（转人工前使用），把已收集的用户信息预填进工单，避免用户重复描述。",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string", "description": "用户 ID，如 u1001"},
                    "order_id": {"type": "string", "description": "相关订单号，可空"},
                    "issue_type": {"type": "string", "description": "问题类型：质量投诉 / 退换货 / 物流 / 其他"},
                    "description": {"type": "string", "description": "问题描述摘要"},
                },
                "required": ["user_id", "issue_type", "description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_warranty",
            "description": "查询某品类的保修政策（整机/主要部件保修期限与注意事项）。用户问保修政策时使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "商品品类，如：电子产品、大家电、个护电器、服装、鞋帽、家居、数码"},
                },
                "required": ["category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_return_progress",
            "description": "查询订单的退货申请进度与审核时效。用户问'什么时候审核''审核进度''退货到哪一步了'时使用——必须用本工具查询，不要凭记忆回答审核时效。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "description": "12 位订单号"},
                },
                "required": ["order_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_human",
            "description": "转接人工客服。用户情绪激烈、明确要求人工、或系统无法给出有把握的答复时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "转人工原因，如：用户要求 / 复杂问题 / 无法确认"},
                },
                "required": ["reason"],
            },
        },
    },
]

# 注册表：工具名 → 执行函数（tool_layer 按 name 分派）
EXECUTORS: dict = {
    "query_logistics": executors.query_logistics,
    "query_order": executors.query_order,
    "apply_return": executors.apply_return,
    "create_ticket": executors.create_ticket,
    "query_warranty": executors.query_warranty,
    "query_return_progress": executors.query_return_progress,
    "request_human": executors.request_human,
}

# 工具 → 意图映射：工具调用结果要回写 L1 会话状态（当前意图）供多轮管理使用
TOOL_INTENTS: dict = {
    "query_logistics": "查物流",
    "query_order": "查物流",
    "apply_return": "退换货申请",
    "create_ticket": "转人工",
    "query_warranty": "商品参数咨询",
    "query_return_progress": "退换货申请",
    "request_human": "转人工",
}
