"""⑥ pipeline 真实冒烟：一段多轮对话体检（规则层/上下文层/工具层全链路）。

用法：.venv/Scripts/python.exe scripts/smoke_pipeline.py
说明：前几轮走规则层（零 LLM 成本），仅模糊问题会调 DeepSeek（少量费用）。
面试演示前跑一遍，确认整条链路可用。
"""
import sys
from pathlib import Path

# 直接以脚本方式运行时 sys.path[0] 是 scripts/ 目录，需手动把项目根目录加入路径
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.funnel.pipeline import FunnelPipeline

pipeline = FunnelPipeline()
SESSION = "smoke-s1"

# 多轮对话：覆盖规则层直答 / 规则层查表 / 上下文层 / 转人工
TURNS = [
    ("u1001", "我的订单 202610200002 到哪了"),
    ("u1001", "洗衣机保修几年"),
    ("u1001", "订单 202610180003 我要退货"),
    ("u1001", "这个机器出故障了有人管吗"),
    ("u1001", "我要找人工客服"),
]

for user_id, text in TURNS:
    result = pipeline.process(SESSION, text, user_id=user_id)
    trace = result["trace"]
    # 打印每轮命中的层与依据（轨迹面板的雏形输出）
    hit_layer = next((k for k, v in trace.items() if isinstance(v, dict) and v.get("matched")), "无")
    print(f"\n{'=' * 50}\n>>> 用户：{text}")
    print(f"命中层: {hit_layer} | 意图: {result['intent']} | 依据: {trace.get(hit_layer, {}).get('rule_id')} | 耗时: {trace.get(hit_layer, {}).get('cost_ms')}ms")
    print(f"回复: {result['reply']['content']}")
