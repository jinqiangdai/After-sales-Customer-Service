"""规则表加载器：意图分派规则与业务规则共用（技术选型：规则基础设施统一）。

规则表位于 data/rules/*.json，修改配置无需改代码（PRD 8 可配置要求）。
"""
import json
import pathlib

RULES_DIR = pathlib.Path(__file__).resolve().parents[2] / "data" / "rules"


def load_rules(name: str) -> dict:
    """加载规则表 JSON 文件，如 load_rules("intent_rules.json")。"""
    return json.loads((RULES_DIR / name).read_text(encoding="utf-8"))
