"""C-3 工具层真实冒烟测试：真调 DeepSeek 验证 Function Calling 连通性与行为（测试策略 B）。

用法：.venv/Scripts/python.exe scripts/smoke_tool_layer.py
说明：消耗少量 API 费用，需要 .env 已配置 LLM_API_KEY 且网络可达。
面试演示前跑一遍，作为"真实链路体检"。
"""
import sys
from pathlib import Path

# 直接以脚本方式运行时 sys.path[0] 是 scripts/ 目录，需手动把项目根目录加入路径
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.funnel.tool_layer import ToolLayer

layer = ToolLayer()

# 三条用例覆盖：格式特征+工具调用 / 查表类工具 / 转人工通道
CASES = [
    "我的订单 202610200002 到哪了",
    "洗衣机保修几年",
    "我要找人工客服",
]

for text in CASES:
    print(f"\n{'=' * 50}\n>>> 用户：{text}")
    result = layer.process("smoke-s1", text)
    print(f"层: {result['layer']} | 意图: {result['intent']} | 依据: {result['rule_id']} | 置信度: {result['confidence']}")
    print(f"回复:\n{result['reply']['content']}")
    if result.get("trace"):
        print(f"trace: {result['trace']}")
