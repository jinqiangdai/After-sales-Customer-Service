"""演示数据日期刷新工具：把 data/ 下订单/物流/案例的日期整体平移，
使窗口场景相对「今天」恢复设计口径；同步平移测试中的 FixedDate。

用法：.venv/Scripts/python.exe scripts/refresh_demo_dates.py [--anchor YYYY-MM-DD]
说明：平移天数 = 今天 - 锚点（默认锚点为上次刷新日期 2026-11-04）。
数据文件中的日期按设计场景相对锚点构建，整体平移后所有"第 N 天"场景复原。
"""
import json
import pathlib
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

# 直接以脚本方式运行时 sys.path[0] 是 scripts/ 目录
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DEFAULT_ANCHOR = "2026-11-04"
PROJECT = Path(__file__).resolve().parents[1]

DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2})?")


def shift_text(text: str, delta: timedelta) -> str:
    """把文本中的日期时间整体平移 delta。"""

    def repl(m):
        raw = m.group(0)
        for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw, fmt)
                return (dt + delta).strftime(fmt)
            except ValueError:
                continue
        return raw

    return DATETIME_RE.sub(repl, text)


def shift_fixed_date(text: str, delta: timedelta) -> str:
    """平移测试文件中的 FixedDate（cls(2026, 11, 5) 形式）。"""
    def repl(m):
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3))) + delta
        return f"cls({d.year}, {d.month}, {d.day})"
    return re.sub(r"cls\((\d{4}), (\d{1,2}), (\d{1,2})\)", repl, text)


def main() -> None:
    anchor = sys.argv[sys.argv.index("--anchor") + 1] if "--anchor" in sys.argv else DEFAULT_ANCHOR
    days = (date.today() - date.fromisoformat(anchor)).days
    if days <= 0:
        print(f"今天（{date.today()}）不晚于锚点（{anchor}），无需刷新")
        return
    delta = timedelta(days=days)
    print(f"平移 {days} 天（锚点 {anchor} → 今天 {date.today()}）")

    # 1. 数据文件
    for name in ["orders.json", "logistics.json", "history_cases.json"]:
        p = PROJECT / "data" / name
        new = shift_text(p.read_text(encoding="utf-8"), delta)
        p.write_text(new, encoding="utf-8")
        json.loads(new)  # 校验 JSON 合法性
        print(f"  已刷新 data/{name}")

    # 2. 测试 FixedDate
    for name in ["test_engine.py", "test_tool_layer.py"]:
        p = PROJECT / "tests" / name
        text = p.read_text(encoding="utf-8")
        new = shift_fixed_date(text, delta)
        p.write_text(new, encoding="utf-8")
        print(f"  已平移 tests/{name} 的 FixedDate")

    print("完成。提醒：docs/测试用例-规则引擎.md 里的天数口径如引用旧日期，也需同步更新。")


if __name__ == "__main__":
    main()
