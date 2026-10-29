"""规则引擎与工具执行函数共用的数据访问层。

模拟数据（订单/物流/规则表 JSON）与 Redis（实时退货申请/工单）的统一入口，
放在独立模块是为了避免 engine 与 executors 相互依赖（executors 依赖 engine）。

设计说明：订单/物流/规则表模拟真实系统的接口与规则库；实时退货申请写
Redis（与工单同库），查询时与订单种子数据合并，保证"刚受理的申请"立即可见。
"""
import json
import pathlib
from datetime import date, datetime

import redis

from app.config import settings

DATA_DIR = pathlib.Path(__file__).resolve().parents[2] / "data"


def load_data(name: str):
    """加载 data/ 下的 JSON 数据文件（订单、物流、规则表）。"""
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def redis_client() -> redis.Redis:
    """Redis 连接（实时退货申请、工单存储），与记忆模块共用同一个 Memurai 服务。"""
    return redis.Redis.from_url(settings.redis_url, decode_responses=True)


def find_order(order_id: str) -> dict | None:
    """按订单号查订单，不存在返回 None。"""
    for o in load_data("orders.json"):
        if o["order_id"] == order_id:
            return o
    return None


def live_return_request(order_id: str) -> dict | None:
    """读取 Redis 中的实时退货申请（引擎受理时写入），无则返回 None。

    订单文件里的 return_request 是种子数据；实时受理的申请写入 Redis，
    查询时必须两者合并——否则"刚受理的申请"在查询时不可见。
    """
    r = redis_client()
    return r.hgetall(f"return_request:{order_id}") or None


def days_since_signed_next_day(signed_at: str) -> int:
    """计算「自签收次日起」的第几天（RET-001 口径：签收次日为第 1 天）。"""
    signed = datetime.strptime(signed_at, "%Y-%m-%d %H:%M:%S").date()
    return (date.today() - signed).days
