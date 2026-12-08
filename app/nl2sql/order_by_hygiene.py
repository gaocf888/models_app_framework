"""PostgreSQL ORDER BY 卫生：禁止双 ORDER BY；DISTINCT ON 与排序键对齐。"""

from __future__ import annotations

import re

_ORDER_BY_RE = re.compile(r"(?is)\bORDER\s+BY\b")
_DISTINCT_ON_RE = re.compile(
    r"(?is)\bDISTINCT\s+ON\s*\(\s*([^)]+?)\s*\)"
)
_LIMIT_OR_END = re.compile(r"(?is)\bLIMIT\b|;|$")


def count_top_level_order_by(sql: str) -> int:
    """统计引号外、括号深度 0 的 ORDER BY 次数。"""
    s = sql or ""
    count = 0
    depth = 0
    quote: str | None = None
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if quote == "'":
            if ch == "'" and i + 1 < n and s[i + 1] == "'":
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth == 0:
            m = _ORDER_BY_RE.match(s, i)
            if m:
                count += 1
                i = m.end()
                continue
        i += 1
    return count


def _first_distinct_on_grain(sql: str) -> str | None:
    m = _DISTINCT_ON_RE.search(sql or "")
    if not m:
        return None
    grain = m.group(1).strip()
    # 取第一个表达式（通常为 station_name / alias.station_name）
    grain = grain.split(",")[0].strip()
    return grain or None


def merge_duplicate_order_by(sql: str) -> tuple[str, list[str]]:
    """
    合并最外层重复 ORDER BY。

    - 有 DISTINCT ON (g)：保留 ``ORDER BY g, data_time DESC``；
      若原 SQL 还有 ABS(...) 等次要排序，外包一层 ``SELECT * FROM (...) snap ORDER BY ABS(...)``。
    - 无 DISTINCT ON：保留第一段 ORDER BY，删除后续顶层 ORDER BY。
    """
    notes: list[str] = []
    s = (sql or "").strip()
    if not s:
        return s, notes
    if count_top_level_order_by(s) < 2:
        return s, notes

    grain = _first_distinct_on_grain(s)
    # 切出顶层 ORDER BY 段（从第一个 ORDER BY 到 LIMIT/;/结尾）
    m_first = None
    depth = 0
    quote: str | None = None
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if quote == "'":
            if ch == "'" and i + 1 < n and s[i + 1] == "'":
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth == 0:
            m = _ORDER_BY_RE.match(s, i)
            if m:
                m_first = m
                break
        i += 1
    if m_first is None:
        return s, notes

    start = m_first.start()
    # 找 LIMIT 或结尾（顶层）
    end = n
    j = m_first.end()
    depth = 0
    quote = None
    while j < n:
        ch = s[j]
        if quote == "'":
            if ch == "'" and j + 1 < n and s[j + 1] == "'":
                j += 2
                continue
            if ch == "'":
                quote = None
            j += 1
            continue
        if quote in ('"', "`"):
            if ch == quote:
                quote = None
            j += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            j += 1
            continue
        if ch == "(":
            depth += 1
            j += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            j += 1
            continue
        if depth == 0 and re.match(r"(?i)\bLIMIT\b", s[j:]):
            end = j
            break
        j += 1

    order_blob = s[start:end]
    tail = s[end:]
    head = s[:start].rstrip()

    abs_m = re.search(r"(?is)\bABS\s*\(", order_blob)
    if grain:
        # DISTINCT ON：内层必须 ORDER BY grain, data_time DESC
        # 若 grain 带表前缀，data_time 尽量同前缀
        if "." in grain:
            alias = grain.rsplit(".", 1)[0]
            dt = f"{alias}.data_time"
        else:
            dt = "data_time"
        inner_order = f"ORDER BY {grain}, {dt} DESC"
        if abs_m:
            # 外层按 ABS 排序（列名猜测 core 别名难，直接保留 ABS 表达式片段）
            abs_expr = abs_m.group(0)
            # 取 ABS(...) 完整调用
            abs_start = abs_m.start()
            k = abs_m.end() - 1
            depth_a = 0
            while k < len(order_blob):
                if order_blob[k] == "(":
                    depth_a += 1
                elif order_blob[k] == ")":
                    depth_a -= 1
                    if depth_a == 0:
                        k += 1
                        break
                k += 1
            abs_call = order_blob[abs_start:k]
            wrapped = (
                f"SELECT * FROM ({head} {inner_order}) snap "
                f"ORDER BY {abs_call} DESC NULLS LAST"
            )
            notes.append("order_by_merge_distinct_on_abs_outer")
            return (wrapped + (" " + tail.strip() if tail.strip() else "")).strip(), notes
        notes.append("order_by_merge_distinct_on")
        return f"{head} {inner_order}{(' ' + tail.strip()) if tail.strip() else ''}".strip(), notes

    # 无 DISTINCT ON：只保留到第一个 ORDER BY 内容直至第二个 ORDER BY 之前
    parts = list(_ORDER_BY_RE.finditer(order_blob))
    if len(parts) >= 2:
        first_clause = order_blob[: parts[1].start()].rstrip()
        notes.append("order_by_merge_drop_extra")
        return f"{head} {first_clause}{(' ' + tail.strip()) if tail.strip() else ''}".strip(), notes
    return s, notes


def validate_single_top_level_order_by(sql: str) -> tuple[bool, str | None]:
    n = count_top_level_order_by(sql)
    if n >= 2:
        return False, f"multiple top-level ORDER BY clauses ({n}); use one ORDER BY only"
    return True, None
