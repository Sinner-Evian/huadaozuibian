"""简单文件缓存：按 query 哈希，默认 TTL 24 小时。

只用标准库，不引入额外依赖。缓存文件落在 data/cache/ 下。

TTL 可用环境变量 ZHIHU_CACHE_TTL_HOURS 覆盖（单位：小时）。
公网演示期间把它设大（例如 168＝7 天），预热过的示例查询就能长期走缓存、
零接口调用、50ms 返回；不设则沿用 24 小时的开发默认值。
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any


def _ttl_seconds() -> int:
    """读环境变量决定 TTL；非法值一律回落到 24 小时，不让配置错误拖垮缓存。"""
    raw = os.environ.get("ZHIHU_CACHE_TTL_HOURS", "").strip()
    if raw:
        try:
            hours = float(raw)
            if hours > 0:
                return int(hours * 3600)
        except ValueError:
            pass
    return 24 * 3600


TTL_SECONDS = _ttl_seconds()

_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache"


def _key(query: str, lang: str = "zh", suffix: str = "") -> str:
    raw = f"{query.strip()}|{lang}|{suffix}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _path(key: str) -> Path:
    return _CACHE_DIR / f"{key}.json"


def get(query: str, lang: str = "zh", suffix: str = "") -> dict[str, Any] | None:
    """命中且未过期则返回缓存内容，否则 None。任何异常都当未命中。"""
    path = _path(_key(query, lang, suffix))
    try:
        if not path.is_file():
            return None
        # 实时读 TTL，而不是用导入时固化的 TTL_SECONDS：
        # 服务进程可能在环境变量设置之前就导入了本模块。
        if time.time() - path.stat().st_mtime > _ttl_seconds():
            return None
        with path.open("r", encoding="utf-8") as fp:
            payload = json.load(fp)
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def set(query: str, value: dict[str, Any], lang: str = "zh",
        suffix: str = "") -> None:
    """写入缓存。失败不抛错，缓存只是加速手段。

    注意：这里直接写目标文件，不用"临时文件 + os.replace"。
    Windows 上 replace 目标被占用时会失败并残留 .tmp，反而导致缓存永不命中。
    """
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = _path(_key(query, lang, suffix))
        with path.open("w", encoding="utf-8") as fp:
            json.dump(value, fp, ensure_ascii=False, indent=2)
    except (OSError, TypeError, ValueError):
        pass


def drop(query: str, lang: str = "zh", suffix: str = "") -> bool:
    """删除单条缓存。用于录屏「半预热」：只让某一条走实时检索。"""
    try:
        path = _path(_key(query, lang, suffix))
        if path.is_file():
            path.unlink()
            return True
    except OSError:
        pass
    return False


def clear() -> int:
    """清空缓存，返回删除数量。"""
    count = 0
    try:
        for p in _CACHE_DIR.glob("*.json"):
            p.unlink()
            count += 1
    except OSError:
        pass
    return count
