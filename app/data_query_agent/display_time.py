"""列表 / 导出 / HUD 点展示用墙钟时间，避免 ISO 的 T 与时区后缀。"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


def format_display_temporal(value: Any) -> Any:
    """datetime/date → ``YYYY-MM-DD[ HH:MM:SS]``；已是 ``...T...`` 的字符串同样改空格。"""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.replace(tzinfo=None)
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        s = value.strip()
        # 2026-12-04T23:00:00 / ...Z / ...+08:00
        if len(s) >= 19 and s[4] == "-" and s[7] == "-" and s[10] == "T":
            return f"{s[0:10]} {s[11:19]}"
    return value
