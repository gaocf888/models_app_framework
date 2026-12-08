"""SQL 方言适配（TiDB/MySQL ↔ PostgreSQL）。"""

from __future__ import annotations

import os
import re

from app.nl2sql.nl2sql_business_profile import get_nl2sql_business_profile

# ISO 周一起点（与 MySQL WEEKDAY=0→周一、PG date_trunc('week') 一致）
_PG_WEEK_START = "(date_trunc('week', CURRENT_DATE)::date)"

# 须在全局 CURDATE()→CURRENT_DATE 之前处理，否则 WEEKDAY(CURDATE()) 会被拆坏
_WEEK_START_PATTERNS: tuple[str, ...] = (
    # MySQL 标准「本周一起点」
    r"DATE_SUB\s*\(\s*CURDATE\s*\(\s*\)\s*,\s*INTERVAL\s+WEEKDAY\s*\(\s*CURDATE\s*\(\s*\)\s*\)\s+DAY\s*\)",
    r"DATE_SUB\s*\(\s*CURRENT_DATE\s*,\s*INTERVAL\s+WEEKDAY\s*\(\s*CURRENT_DATE\s*\)\s+DAY\s*\)",
    r"DATE_SUB\s*\(\s*CURRENT_DATE\s*,\s*INTERVAL\s+WEEKDAY\s*\(\s*CURDATE\s*\(\s*\)\s*\)\s+DAY\s*\)",
    # LLM / 半适配残留：CURRENT_DATE - INTERVAL '1 day' * WEEKDAY(...)
    r"CURRENT_DATE\s*-\s*INTERVAL\s+'1\s+day'\s*\*\s*WEEKDAY\s*\(\s*CURRENT_DATE\s*\)",
    r"CURRENT_DATE\s*-\s*INTERVAL\s+'1\s+day'\s*\*\s*WEEKDAY\s*\(\s*CURDATE\s*\(\s*\)\s*\)",
    r"CURRENT_DATE\s*-\s*INTERVAL\s+1\s+DAY\s*\*\s*WEEKDAY\s*\(\s*CURRENT_DATE\s*\)",
    r"CURRENT_DATE\s*-\s*INTERVAL\s+1\s+DAY\s*\*\s*WEEKDAY\s*\(\s*CURDATE\s*\(\s*\)\s*\)",
)

_KNOWN_PG_REPLACEMENTS: dict[str, str] = {
    # 精确字面量优先于 CURDATE() 全局替换
    "DATE_SUB(CURDATE(), INTERVAL WEEKDAY(CURDATE()) DAY)": _PG_WEEK_START,
    "DATE_SUB(CURDATE(), INTERVAL 1 DAY)": "(CURRENT_DATE - INTERVAL '1 day')",
    "DATE_FORMAT(CURDATE(), '%Y-%m-01')": "(date_trunc('month', CURRENT_DATE)::date)",
    "DATE_FORMAT(CURDATE(), '%Y-01-01')": "(date_trunc('year', CURRENT_DATE)::date)",
    "CURDATE()": "CURRENT_DATE",
    "NOW()": "NOW()",
}


def get_sql_dialect() -> str:
    profile = get_nl2sql_business_profile()
    if profile and profile.sql_dialect:
        return profile.sql_dialect.strip().lower()
    return (os.getenv("NL2SQL_SQL_DIALECT") or "tidb").strip().lower()


def is_postgres_dialect() -> bool:
    d = get_sql_dialect()
    return d in {"postgres", "postgresql", "pg"}


def adapt_time_expr(expr: str) -> str:
    """将 MySQL 风格时间表达式适配为目标方言。"""
    if not expr or not is_postgres_dialect():
        return expr
    return adapt_mysql_time_expr_to_postgres(expr)


def adapt_mysql_time_expr_to_postgres(expr: str) -> str:
    out = expr.strip()

    # 1) 「本周一起点」整式替换（必须先于 CURDATE() 全局替换）
    for pat in _WEEK_START_PATTERNS:
        out = re.sub(pat, _PG_WEEK_START, out, flags=re.IGNORECASE)

    # 2) 已知精确字面量（含 week 与昨日等）
    for src, dst in _KNOWN_PG_REPLACEMENTS.items():
        out = out.replace(src, dst)

    out = out.replace(
        "DATE_FORMAT(CURRENT_DATE, '%Y-%m-01')",
        "(date_trunc('month', CURRENT_DATE)::date)",
    )
    out = out.replace(
        "DATE_FORMAT(CURRENT_DATE, '%Y-01-01')",
        "(date_trunc('year', CURRENT_DATE)::date)",
    )

    out = re.sub(
        r"YEAR\s*\(\s*CURRENT_DATE\s*\)",
        "EXTRACT(YEAR FROM CURRENT_DATE)::int",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"MONTH\s*\(\s*CURRENT_DATE\s*\)",
        "EXTRACT(MONTH FROM CURRENT_DATE)::int",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"YEAR\s*\(\s*CURDATE\s*\(\s*\)\s*\)",
        "EXTRACT(YEAR FROM CURRENT_DATE)::int",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"MONTH\s*\(\s*CURDATE\s*\(\s*\)\s*\)",
        "EXTRACT(MONTH FROM CURRENT_DATE)::int",
        out,
        flags=re.IGNORECASE,
    )

    # 残留 WEEKDAY(...)：对齐 MySQL WEEKDAY（周一=0）→ ISODOW-1
    out = re.sub(
        r"WEEKDAY\s*\(\s*CURDATE\s*\(\s*\)\s*\)",
        "(EXTRACT(ISODOW FROM CURRENT_DATE)::int - 1)",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"WEEKDAY\s*\(\s*CURRENT_DATE\s*\)",
        "(EXTRACT(ISODOW FROM CURRENT_DATE)::int - 1)",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"WEEKDAY\s*\(([^)]+)\)",
        r"(EXTRACT(ISODOW FROM \1)::int - 1)",
        out,
        flags=re.IGNORECASE,
    )

    # DATE(CONCAT(YEAR(CURDATE()), '-MM-01'|'-MM-DD')) → make_date(...)
    def _date_concat_year_month(m: re.Match[str]) -> str:
        month = int(m.group(1))
        day = int(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else 1
        return f"make_date(EXTRACT(YEAR FROM CURRENT_DATE)::int, {month}, {day})"

    for pat in (
        r"DATE\s*\(\s*CONCAT\s*\(\s*YEAR\s*\(\s*CURDATE\s*\(\s*\)\s*\)\s*,\s*'-(\d{2})-(\d{2})'\s*\)\s*\)",
        r"DATE\s*\(\s*CONCAT\s*\(\s*EXTRACT\(YEAR FROM CURRENT_DATE\)::int\s*,\s*'-(\d{2})-(\d{2})'\s*\)\s*\)",
        r"DATE\s*\(\s*CONCAT\s*\(\s*YEAR\s*\(\s*CURDATE\s*\(\s*\)\s*\)\s*,\s*'-(\d{2})-01'\s*\)\s*\)",
        r"DATE\s*\(\s*CONCAT\s*\(\s*EXTRACT\(YEAR FROM CURRENT_DATE\)::int\s*,\s*'-(\d{2})-01'\s*\)\s*\)",
    ):
        out = re.sub(pat, _date_concat_year_month, out, flags=re.IGNORECASE)

    # STR_TO_DATE(CONCAT(DATE_FORMAT(CURDATE(), '%Y-%m-'), LPAD(n, 2, '0')), '%Y-%m-%d')
    def _str_to_date_month_day(m: re.Match[str]) -> str:
        day = int(m.group(1))
        return (
            "make_date(EXTRACT(YEAR FROM CURRENT_DATE)::int, "
            f"EXTRACT(MONTH FROM CURRENT_DATE)::int, {day})"
        )

    out = re.sub(
        r"STR_TO_DATE\s*\(\s*CONCAT\s*\(\s*DATE_FORMAT\s*\(\s*CURDATE\s*\(\s*\)\s*,\s*'%Y-%m-'\s*\)\s*,\s*"
        r"LPAD\s*\(\s*(\d+)\s*,\s*2\s*,\s*'0'\s*\)\s*\)\s*,\s*'%Y-%m-%d'\s*\)",
        _str_to_date_month_day,
        out,
        flags=re.IGNORECASE,
    )

    _this_quarter_start = (
        "(date_trunc('month', CURRENT_DATE)::date "
        "- ((EXTRACT(MONTH FROM CURRENT_DATE)::int - 1) % 3) * INTERVAL '1 month')"
    )
    _quarter_patterns = (
        r"DATE_SUB\s*\(\s*DATE_FORMAT\s*\(\s*CURRENT_DATE\s*,\s*'%Y-%m-01'\s*\)\s*,\s*"
        r"INTERVAL\s*\(\(\s*MONTH\s*\(\s*CURRENT_DATE\s*\)\s*-\s*1\s*\)\s*%\s*3\s*\)\s*MONTH\s*\)",
        r"DATE_SUB\s*\(\s*\(date_trunc\('month', CURRENT_DATE\)::date\)\s*,\s*"
        r"INTERVAL\s*\(\(\s*EXTRACT\(MONTH FROM CURRENT_DATE\)::int\s*-\s*1\s*\)\s*%\s*3\s*\)\s*MONTH\s*\)",
    )
    for pat in _quarter_patterns:
        out = re.sub(pat, _this_quarter_start, out, flags=re.IGNORECASE)

    # DATE_SUB/DATE_ADD(expr, INTERVAL n UNIT)；expr 可含嵌套括号（如 date_trunc('week', ...)）
    out = _rewrite_date_arith_calls(out, fn="DATE_SUB", op="-")
    out = _rewrite_date_arith_calls(out, fn="DATE_ADD", op="+")

    out = re.sub(r"\bDATE\s*\(\s*'([^']+)'\s*\)", r"'\1'::date", out, flags=re.IGNORECASE)
    return out


_UNIT_MAP = {
    "day": "day",
    "days": "days",
    "week": "week",
    "weeks": "weeks",
    "month": "month",
    "months": "months",
    "year": "year",
    "years": "years",
    "hour": "hour",
    "hours": "hours",
    "minute": "minute",
    "minutes": "minutes",
}


def _rewrite_date_arith_calls(sql: str, *, fn: str, op: str) -> str:
    """把 DATE_SUB/DATE_ADD 改成 PG 算术；首参支持嵌套括号（避免 [^,]+ 截断）。"""
    token = fn.upper()
    out = sql
    needle = token.lower() + "("
    # 反复扫描直至无更多可改写调用
    for _ in range(32):
        low = out.lower()
        idx = low.find(needle)
        found = False
        while idx >= 0:
            start_args = idx + len(needle)
            depth = 1
            i = start_args
            while i < len(out) and depth > 0:
                ch = out[i]
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                i += 1
            if depth != 0:
                break
            end = i
            inside = out[start_args : end - 1]
            m = re.match(
                r"^(.*),\s*INTERVAL\s+(\d+)\s+(\w+)\s*$",
                inside,
                flags=re.IGNORECASE | re.DOTALL,
            )
            if not m:
                idx = low.find(needle, idx + 1)
                continue
            inner = m.group(1).strip()
            n = m.group(2)
            unit = m.group(3).lower()
            pg_unit = _UNIT_MAP.get(unit, unit)
            # 内层若仍含 DATE_*，先只做浅层 CURDATE 等替换，避免无界递归；
            # 外层循环会继续吃掉残留 DATE_SUB。
            inner_pg = inner
            for old, new in _KNOWN_PG_REPLACEMENTS.items():
                inner_pg = re.sub(re.escape(old), new, inner_pg, flags=re.IGNORECASE)
            inner_pg = re.sub(
                r"\bCURDATE\s*\(\s*\)", "CURRENT_DATE", inner_pg, flags=re.IGNORECASE
            )
            repl = f"({inner_pg} {op} INTERVAL '{n} {pg_unit}')"
            out = out[:idx] + repl + out[end:]
            found = True
            break
        if not found:
            break
    return out


def adapt_time_window(start_expr: str, end_expr: str) -> tuple[str, str]:
    return adapt_time_expr(start_expr), adapt_time_expr(end_expr)


def scrub_mysql_weekday_for_postgres(sql: str) -> str:
    """
    仅清洗 SQL 中的 MySQL WEEKDAY / 「本周一起点」残留（不改动其它字面量）。

    用于 Postgres 路径在时间窗改写之后，去掉 LLM 或半适配留下的 WEEKDAY()。
    """
    if not sql:
        return sql
    out = sql
    for pat in _WEEK_START_PATTERNS:
        out = re.sub(pat, _PG_WEEK_START, out, flags=re.IGNORECASE)
    out = re.sub(
        r"WEEKDAY\s*\(\s*CURDATE\s*\(\s*\)\s*\)",
        "(EXTRACT(ISODOW FROM CURRENT_DATE)::int - 1)",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"WEEKDAY\s*\(\s*CURRENT_DATE\s*\)",
        "(EXTRACT(ISODOW FROM CURRENT_DATE)::int - 1)",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"WEEKDAY\s*\(([^)]+)\)",
        r"(EXTRACT(ISODOW FROM \1)::int - 1)",
        out,
        flags=re.IGNORECASE,
    )
    return out
