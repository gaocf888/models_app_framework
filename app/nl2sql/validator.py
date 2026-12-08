from __future__ import annotations

import re
from typing import Iterable


def _starts_sql_word(s: str, i: int, word: str) -> bool:
    n = len(word)
    if i + n > len(s):
        return False
    if s[i : i + n].lower() != word:
        return False
    before = s[i - 1] if i > 0 else " "
    la = s[i + n] if i + n < len(s) else " "
    if (before.isalnum() or before == "_") or (la.isalnum() or la == "_"):
        return False
    return True


def _find_matching_paren(sql: str, open_idx: int) -> int:
    """open_idx 指向 '('，返回匹配的 ')' 下标，失败返回 -1。"""
    if open_idx >= len(sql) or sql[open_idx] != "(":
        return -1
    depth = 0
    quote: str | None = None
    i = open_idx
    n = len(sql)
    while i < n:
        ch = sql[i]
        if quote == "'":
            if ch == "'" and (i + 1 < n and sql[i + 1] == "'"):
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            if ch == quote and (i + 1 < n and sql[i + 1] == quote):
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if quote:
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth -= 1
            i += 1
            if depth == 0:
                return i - 1
            continue
        i += 1
    return -1


def _extract_main_from_clause(normalized_sql: str) -> str | None:
    """取最外层 SELECT 对应的 FROM 子句片段（不含 FROM 关键字），失败返回 None。"""
    s = (normalized_sql or "").strip()
    if not s:
        return None
    n = len(s)
    i = 0
    quote: str | None = None
    depth = 0
    from_pos: int | None = None
    while i < n:
        ch = s[i]
        if quote == "'":
            if ch == "'" and (i + 1 < n and s[i + 1] == "'"):
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            if ch == quote and (i + 1 < n and s[i + 1] == quote):
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if quote:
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
        if depth == 0 and _starts_sql_word(s, i, "from"):
            from_pos = i + 4
            while from_pos < n and s[from_pos].isspace():
                from_pos += 1
            break
        i += 1
    if from_pos is None:
        return None
    i = from_pos
    quote = None
    depth = 0
    segment_start = i
    while i < n:
        ch = s[i]
        if quote == "'":
            if ch == "'" and (i + 1 < n and s[i + 1] == "'"):
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            if ch == quote and (i + 1 < n and s[i + 1] == quote):
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if quote:
            i += 1
            continue
        if ch == "(":
            depth += 1
            i += 1
            continue
        if ch == ")":
            depth -= 1
            i += 1
            continue
        if depth == 0:
            for kw in ("where", "group", "order", "having", "limit", "union", "window"):
                if _starts_sql_word(s, i, kw):
                    return s[segment_start:i].strip()
        i += 1
    return s[segment_start:].strip()


def _split_from_clause_atoms(from_clause: str) -> list[str]:
    """将 FROM 子句拆成表项（逗号 / JOIN 分隔），不含 ON 之后内容。"""
    fc = (from_clause or "").strip()
    if not fc:
        return []
    chunks: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    i = 0
    n = len(fc)

    def flush() -> None:
        t = "".join(buf).strip()
        if t:
            chunks.append(t)
        buf.clear()

    while i < n:
        ch = fc[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'" and (i + 1 < n and fc[i + 1] == "'"):
                buf.append("'")
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            buf.append(ch)
            if ch == quote and (i + 1 < n and fc[i + 1] == quote):
                buf.append(ch)
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if quote:
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
            continue
        if depth == 0 and ch == ",":
            flush()
            i += 1
            continue
        if depth == 0 and _starts_sql_word(fc, i, "join"):
            flush()
            i += 4
            while i < n and fc[i].isspace():
                i += 1
            for w in ("inner", "outer", "left", "right", "cross", "full"):
                lw = len(w)
                if i + lw <= n and _starts_sql_word(fc, i, w):
                    i += lw
                    while i < n and fc[i].isspace():
                        i += 1
            continue
        buf.append(ch)
        i += 1
    flush()
    out: list[str] = []
    for chunk in chunks:
        atom = _strip_trailing_on_clause(chunk)
        if atom:
            out.append(atom)
    return out


def _strip_trailing_on_clause(atom: str) -> str:
    s = atom.strip()
    if not s:
        return ""
    depth = 0
    quote: str | None = None
    i = 0
    n = len(s)
    on_at: int | None = None
    while i < n:
        ch = s[i]
        if quote == "'":
            if ch == "'" and (i + 1 < n and s[i + 1] == "'"):
                i += 2
                continue
            if ch == "'":
                quote = None
            i += 1
            continue
        if quote in ('"', "`"):
            if ch == quote and (i + 1 < n and s[i + 1] == quote):
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            continue
        if quote:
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
        if depth == 0 and _starts_sql_word(s, i, "on"):
            on_at = i
            break
        i += 1
    if on_at is not None:
        return s[:on_at].strip()
    return s


def _clean_ident(tok: str) -> str:
    t = tok.strip().strip("`").strip('"').strip("[]")
    if "." in t:
        t = t.split(".")[-1]
    return t.lower()


def _parse_table_alias_atom(atom: str) -> tuple[str | None, str | None]:
    """
    解析单个 FROM 项，返回 (物理表名小写, 别名小写)。
    子查询返回 (None, alias) 或 (None, None)。
    """
    s = atom.strip()
    if not s:
        return None, None
    if s.startswith("("):
        end = _find_matching_paren(s, 0)
        if end < 0:
            return None, None
        rest = s[end + 1 :].strip()
        if not rest:
            return None, None
        alias = rest.split()[0]
        return None, _clean_ident(alias)
    parts = s.split()
    if not parts:
        return None, None
    join_like = {"inner", "outer", "left", "right", "cross", "full", "straight_join"}
    while parts and parts[0].lower() in join_like:
        parts = parts[1:]
    if not parts:
        return None, None
    upper = [p.upper() for p in parts]
    if len(parts) >= 3 and upper[-2] == "AS":
        table_raw = parts[-3]
        alias_raw = parts[-1]
    elif len(parts) >= 2:
        table_raw = parts[0]
        alias_raw = parts[1]
        if upper[1] in ("ON", "USING"):
            alias_raw = parts[0].split(".")[-1] if "." in parts[0] else parts[0]
            return _clean_ident(table_raw), _clean_ident(alias_raw)
    else:
        table_raw = parts[0]
        alias_raw = parts[0]
    tab = _clean_ident(table_raw)
    als = _clean_ident(alias_raw)
    if not tab:
        return None, None
    if not als:
        als = tab
    return tab, als


class SQLValidator:
    """
    NL2SQL 生成 SQL 的基础校验器（骨架版）。

    - 确保只包含 SELECT 语句；
    - 粗略拦截 UPDATE/DELETE/INSERT/DDL。
    """

    _forbidden_pattern = re.compile(r"\b(UPDATE|DELETE|INSERT|DROP|ALTER|TRUNCATE)\b", re.IGNORECASE)
    _fenced_sql_pattern = re.compile(r"```(?:\w+)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)
    _table_ref_pattern = re.compile(r"\b(?:FROM|JOIN)\s+([`\"\[]?[a-zA-Z_][\w\.]*[`\"\]]?)", re.IGNORECASE)
    _qualified_col_pattern = re.compile(r"\b[a-zA-Z_][\w]*\.([a-zA-Z_][\w]*)\b")
    # PG 里 EXTRACT/SUBSTRING/TRIM 等也用 FROM，不能当表引用
    _FUNCS_USING_FROM_KEYWORD = frozenset(
        {"extract", "substring", "substr", "trim", "overlay"}
    )
    # 日期时间关键字，绝不是物理表
    _PSEUDO_TABLE_NAMES = frozenset(
        {
            "current_date",
            "current_time",
            "current_timestamp",
            "localtime",
            "localtimestamp",
        }
    )
    _keyword_blocklist = {
        "select",
        "from",
        "where",
        "join",
        "inner",
        "left",
        "right",
        "full",
        "on",
        "and",
        "or",
        "as",
        "group",
        "order",
        "by",
        "limit",
        "having",
        "union",
        "all",
        "distinct",
        "case",
        "when",
        "then",
        "else",
        "end",
        "with",
    }

    @classmethod
    def _from_keyword_is_function_arg(cls, sql: str, from_idx: int) -> bool:
        """``EXTRACT/SUBSTRING/TRIM(... FROM ...)`` 中的 FROM 不是表子句。"""
        if not _starts_sql_word(sql, from_idx, "from"):
            return False
        i = from_idx - 1
        depth = 0
        while i >= 0:
            ch = sql[i]
            if ch == ")":
                depth += 1
            elif ch == "(":
                if depth == 0:
                    j = i - 1
                    while j >= 0 and sql[j].isspace():
                        j -= 1
                    end = j + 1
                    while j >= 0 and (sql[j].isalnum() or sql[j] == "_"):
                        j -= 1
                    return sql[j + 1 : end].lower() in cls._FUNCS_USING_FROM_KEYWORD
                depth -= 1
            i -= 1
        return False

    @classmethod
    def extract_table_refs(cls, sql: str) -> list[str]:
        """抽取 FROM/JOIN 物理表引用；跳过函数参数里的 FROM 与日期关键字。"""
        refs: list[str] = []
        for m in cls._table_ref_pattern.finditer(sql or ""):
            if cls._from_keyword_is_function_arg(sql, m.start()):
                continue
            raw = m.group(1)
            name = cls._canonical_identifier(raw)
            if not name or name in cls._keyword_blocklist or name in cls._PSEUDO_TABLE_NAMES:
                continue
            refs.append(raw)
        return refs

    @classmethod
    def normalize_sql(cls, sql: str) -> str:
        """
        归一化 LLM 返回的 SQL 文本，兼容 markdown code block 等包裹格式。
        """
        s = (sql or "").strip()
        if not s:
            return ""

        # 兼容 ```sql ... ``` 包裹，避免校验/执行阶段误判。
        fenced = cls._fenced_sql_pattern.search(s)
        if fenced:
            s = fenced.group(1).strip()

        # 兼容 `sql\nSELECT ...` 这类前缀输出。
        if s.lower().startswith("sql\n"):
            s = s[4:].strip()

        s = cls._collapse_whitespace_preserve_quoted(s)
        return s.rstrip(";").strip()

    @classmethod
    def _collapse_whitespace_preserve_quoted(cls, sql: str) -> str:
        """
        将 SQL 中「引号外」的连续空白（含换行、制表符）压成单个空格，得到紧凑单行语句；
        字符串字面量与引号包裹的标识符内部原样保留（含单引号 ''、双引号 ""、反引号 `` 转义）。
        """
        out: list[str] = []
        i = 0
        n = len(sql)
        quote: str | None = None

        while i < n:
            ch = sql[i]

            if quote == "'":
                out.append(ch)
                if ch == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    quote = None
                i += 1
                continue

            if quote == '"':
                out.append(ch)
                if ch == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        out.append('"')
                        i += 2
                        continue
                    quote = None
                i += 1
                continue

            if quote == "`":
                out.append(ch)
                if ch == "`":
                    if i + 1 < n and sql[i + 1] == "`":
                        out.append("`")
                        i += 2
                        continue
                    quote = None
                i += 1
                continue

            if ch in ("'", '"', "`"):
                quote = ch
                out.append(ch)
                i += 1
                continue

            if ch.isspace():
                j = i
                while j < n and sql[j].isspace():
                    j += 1
                if out and out[-1] != " ":
                    out.append(" ")
                i = j
                continue

            out.append(ch)
            i += 1

        return "".join(out).strip()

    def validate(self, sql: str) -> bool:
        s = self.normalize_sql(sql)
        if not s:
            return False
        if not (s.lower().startswith("select") or s.lower().startswith("with")):
            return False
        if self._forbidden_pattern.search(s):
            return False
        return True

    @classmethod
    def extract_identifiers_from_snippets(cls, snippets: Iterable[str]) -> tuple[set[str], set[str]]:
        """
        从 RAG 片段中提取候选表名/字段名，用于白名单校验。
        """
        text = "\n".join(snippets)
        tables: set[str] = set()
        columns: set[str] = set()

        for m in re.finditer(r"[（(]\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*[）)]", text):
            token = m.group(1).lower()
            if token not in cls._keyword_blocklist:
                tables.add(token)

        for m in re.finditer(r"\b(?:table|表名|数据库表名)\s*[:：]?\s*([a-zA-Z_][a-zA-Z0-9_]*)\b", text, re.IGNORECASE):
            token = m.group(1).lower()
            if token not in cls._keyword_blocklist:
                tables.add(token)

        for m in re.finditer(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\b", text):
            token = m.group(1).lower()
            if token in cls._keyword_blocklist:
                continue
            if "_" in token and len(token) >= 4:
                columns.add(token)

        columns -= tables
        return tables, columns

    def validate_identifiers(
        self,
        sql: str,
        *,
        allowed_tables: set[str] | None = None,
        allowed_columns: set[str] | None = None,
    ) -> tuple[bool, str | None]:
        """
        对 SQL 中出现的表/字段做白名单校验。

        列白名单仅检查主查询 FROM 中物理表别名（或物理表名限定）上的 ``alias.column``；
        子查询别名（如 ``latest.max_start_time``）与 ``validate_column_table_binding`` 一致，跳过。
        """
        s = self.normalize_sql(sql)
        if not s:
            return False, "empty sql"

        raw_table_refs = self.extract_table_refs(s)
        # 地降 PG：schema 白名单 + schema×表 组合（沉降表不可挂 om_result，反之亦然）
        schema_err = self._validate_schema_table_refs(raw_table_refs)
        if schema_err:
            return False, schema_err

        # 运维表：必须带 snapshot_time 最新批次过滤；离线列表须 status=0
        try:
            from app.nl2sql.om_intent import (
                sql_has_latest_snapshot_filter,
                sql_has_offline_status_filter,
                sql_mentions_offline_list,
                sql_mentions_om_tables,
            )

            if sql_mentions_om_tables(s) and not sql_has_latest_snapshot_filter(s):
                return (
                    False,
                    "ops tables require snapshot_time latest-batch filter "
                    "(e.g. snapshot_time = (SELECT max(snapshot_time) FROM om_result.<current t_om_* primary table>))",
                )
            if sql_mentions_offline_list(s) and not sql_has_offline_status_filter(s):
                return (
                    False,
                    "t_om_offline_device_list requires status = 0 "
                    "(current offline devices only)",
                )
        except Exception:  # noqa: BLE001
            pass

        # CTE 别名（WITH name AS (...)）不是物理表：跳过 unknown tables，只校验真实基表
        cte_names = self.extract_cte_names(s)
        tables = {self._canonical_identifier(t) for t in raw_table_refs}
        tables = {
            t
            for t in tables
            if t and t not in cte_names and t not in self._PSEUDO_TABLE_NAMES
        }
        allowed_tables_lower = {t.lower() for t in allowed_tables} if allowed_tables else set()
        if allowed_tables and tables:
            unknown_tables = sorted(t for t in tables if t.lower() not in allowed_tables_lower)
            if unknown_tables:
                return False, f"unknown tables: {', '.join(unknown_tables)}"

        if allowed_columns:
            # 白名单统一按裸列名比对（兼容历史 ``table.column`` 形态）
            allowed_columns_bare = {
                (c.split(".", 1)[-1] if "." in c else c).lower()
                for c in allowed_columns
                if c
            }
            alias_map = self.parse_table_aliases_from_sql(s)
            pat = re.compile(r"\b([a-zA-Z_][\w]*)\.([a-zA-Z_][\w]*)\b")
            cols_to_check: set[str] = set()
            for m in pat.finditer(s):
                if not self._match_index_outside_string_literals(s, m.start()):
                    continue
                left, right = m.group(1).lower(), m.group(2).lower()
                if left in self._keyword_blocklist:
                    continue
                if left in alias_map or (allowed_tables_lower and left in allowed_tables_lower):
                    cols_to_check.add(right)
            if cols_to_check:
                unknown_cols = sorted(c for c in cols_to_check if c not in allowed_columns_bare)
                if unknown_cols:
                    return False, f"unknown columns: {', '.join(unknown_cols)}"

        return True, None

    @staticmethod
    def _match_index_outside_string_literals(sql: str, pos: int) -> bool:
        """pos 为标识符起点时，若落在字符串/反引号标识符字面量内则返回 False。"""
        if pos < 0 or pos > len(sql):
            return False
        i = 0
        n = len(sql)
        quote: str | None = None
        while i < pos:
            ch = sql[i]
            if quote == "'":
                if ch == "'" and (i + 1 < n and sql[i + 1] == "'"):
                    i += 2
                    continue
                if ch == "'":
                    quote = None
                i += 1
                continue
            if quote in ('"', "`"):
                if ch == quote and (i + 1 < n and sql[i + 1] == quote):
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue
            if ch in ("'", '"', "`"):
                quote = ch
            i += 1
        return quote is None

    @classmethod
    def parse_table_aliases_from_sql(cls, sql: str) -> dict[str, str]:
        """
        解析主查询 FROM 子句中的「别名 -> 物理表名」（小写）。
        子查询别名不映射表名，后续列绑定校验会跳过这些别名上的限定列。
        """
        s = cls.normalize_sql(sql)
        if not s:
            return {}
        fc = _extract_main_from_clause(s)
        if not fc:
            return {}
        alias_map: dict[str, str] = {}
        for atom in _split_from_clause_atoms(fc):
            tab, als = _parse_table_alias_atom(atom)
            if tab and als:
                alias_map[als] = tab
        return alias_map

    @classmethod
    def validate_column_table_binding(
        cls,
        sql: str,
        *,
        table_columns: dict[str, set[str]] | None,
    ) -> tuple[bool, str | None]:
        """
        校验 alias.column / table.column 中的列是否属于对应物理表（需 DB 反射得到的 table_columns）。
        """
        if not table_columns:
            return True, None
        s = cls.normalize_sql(sql)
        if not s:
            return True, None
        alias_map = cls.parse_table_aliases_from_sql(s)
        pat = re.compile(r"\b([a-zA-Z_][\w]*)\.([a-zA-Z_][\w]*)\b")
        bad: list[str] = []
        for m in pat.finditer(s):
            if not cls._match_index_outside_string_literals(s, m.start()):
                continue
            left, right = m.group(1).lower(), m.group(2).lower()
            if left in cls._keyword_blocklist:
                continue
            tbl: str | None = None
            if left in alias_map:
                tbl = alias_map[left]
            elif left in table_columns:
                tbl = left
            else:
                continue
            cols = table_columns.get(tbl)
            if not cols:
                continue
            if right not in cols:
                bad.append(f"{left}.{right} (table {tbl} has no column {right})")
        if bad:
            return False, "column-table binding failed: " + "; ".join(bad[:6])
        return True, None

    @staticmethod
    def _canonical_identifier(name: str) -> str:
        t = name.strip().strip("`").strip('"').strip("[]")
        if "." in t:
            t = t.split(".")[-1]
        return t.lower()

    @classmethod
    def extract_cte_names(cls, sql: str) -> set[str]:
        """
        解析 ``WITH [RECURSIVE] name AS (...), name2 AS (...)`` 中的 CTE 名（小写）。

        仅识别 WITH 列表中的定义名；主查询与 CTE 体内对 CTE 的 FROM/JOIN 引用
        在 ``validate_identifiers`` 中据此跳过物理表白名单。
        """
        s = cls.normalize_sql(sql)
        if not s or not s.lower().startswith("with"):
            return set()
        i = 4
        n = len(s)
        while i < n and s[i].isspace():
            i += 1
        if _starts_sql_word(s, i, "recursive"):
            i += len("recursive")
            while i < n and s[i].isspace():
                i += 1
        names: set[str] = set()
        ident_re = re.compile(r'[`"\[]?[A-Za-z_][\w]*[`"\]]?')
        while i < n:
            while i < n and (s[i].isspace() or s[i] == ","):
                i += 1
            if i >= n:
                break
            if _starts_sql_word(s, i, "select"):
                break
            m = ident_re.match(s, i)
            if not m:
                break
            raw_name = m.group(0)
            i = m.end()
            while i < n and s[i].isspace():
                i += 1
            if _starts_sql_word(s, i, "as"):
                i += 2
                while i < n and s[i].isspace():
                    i += 1
            if i >= n or s[i] != "(":
                break
            end = _find_matching_paren(s, i)
            if end < 0:
                break
            name = cls._canonical_identifier(raw_name)
            if name and name not in cls._keyword_blocklist:
                names.add(name)
            i = end + 1
            while i < n and s[i].isspace():
                i += 1
            if i < n and s[i] == ",":
                i += 1
                continue
            break
        return names

    @classmethod
    def _validate_schema_table_refs(cls, raw_table_refs: Iterable[str]) -> str | None:
        """
        若 SQL 带 ``schema.table``：

        - schema ∈ {active 沉降, om_result}；
        - 沉降 schema 不得挂 ``t_om_*``；om_result 仅允许 ``t_om_*``。

        非 subsidence / 无路由时跳过（锅炉等不受影响）。
        """
        try:
            from app.nl2sql.schema_routing import (
                should_apply_subsidence_search_path,
                validate_schema_table_pair,
            )
        except Exception:  # noqa: BLE001
            return None
        if not should_apply_subsidence_search_path():
            return None
        errors: list[str] = []
        for raw in raw_table_refs:
            t = (raw or "").strip().strip("`").strip('"').strip("[]")
            if "." not in t:
                continue
            schema, table = t.split(".", 1)
            schema = schema.strip()
            table = table.strip()
            # 仅取一级 schema.table（忽略更深限定）
            if "." in table:
                table = table.split(".", 1)[0]
            err = validate_schema_table_pair(schema, table)
            if err:
                errors.append(err)
        if not errors:
            return None
        # 合并同类 unknown schemas
        unknown = sorted(
            {
                e.split(":", 1)[-1].strip()
                for e in errors
                if e.startswith("unknown schemas:")
            }
        )
        other = [e for e in errors if not e.startswith("unknown schemas:")]
        parts: list[str] = []
        if unknown:
            parts.append(f"unknown schemas: {', '.join(unknown)}")
        parts.extend(other)
        return "; ".join(parts)

