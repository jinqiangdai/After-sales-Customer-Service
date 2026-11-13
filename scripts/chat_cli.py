"""终端对话调试入口（技术选型轴 F：CLI 保留为开发期调试入口）。

用法：.venv/Scripts/python.exe scripts/chat_cli.py
交互：输入消息回车发送；输入 quit / exit / q / 退出 结束会话。
每轮会打印命中的漏斗层与依据（决策轨迹的终端版），方便调试与讲解。
"""
import sys
import time
from pathlib import Path

# 直接以脚本方式运行时 sys.path[0] 是 scripts/ 目录，需手动把项目根目录加入路径
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# Windows 控制台默认 GBK，强制 UTF-8 输出避免中文乱码
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from app.funnel.pipeline import FunnelPipeline

USER_ID = "u1001"  # 默认模拟用户：李娜（钻石会员），L2 档案种子用户

pipeline = FunnelPipeline()
session_id = "cli-" + time.strftime("%Y%m%d%H%M%S")

print("=" * 50)
print("电商售后智能客服（CLI 调试入口）")
print(f"当前模拟用户：{USER_ID}（李娜，钻石会员）")
print("输入 quit 退出会话")
print("=" * 50)

while True:
    try:
        text = input("\n你: ").strip()
    except (EOFError, KeyboardInterrupt):
        break
    if not text:
        continue
    if text.lower() in ("quit", "exit", "q", "退出"):
        # 会话结束：L1 压缩进 L3（沉淀链路），下次会话开场会召回本次摘要
        summary = pipeline.memory.summarize(session_id, USER_ID)
        print("会话结束，再见。" + ("（已保存会话摘要）" if summary else ""))
        break

    result = pipeline.process(session_id, text, user_id=USER_ID)
    trace = result["trace"]
    hit_layer = next((k for k, v in trace.items() if isinstance(v, dict) and v.get("matched")), "-")
    entry = trace.get(hit_layer, {})
    print(f"客服: {result['reply']['content']}")
    # 决策轨迹（终端版）：命中层 / 依据 / 耗时
    print(f"[轨迹] 层={hit_layer} 依据={entry.get('rule_id', '-')} 耗时={entry.get('cost_ms', '-')}ms")
