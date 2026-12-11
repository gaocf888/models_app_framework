"""将 SchemaLink.suggested_filters 强制写回 SQL（权威名单，不依赖 LLM 抄写）。"""

from __future__ import annotations

import re
from typing import Any

# 参与强制改写的来源（与 schema_linker 写入的 source 对齐）
_AUTHORITATIVE_SOURCES = frozenset(
    {
        "device_station_map",
        "fcb_layer0",
        "fcb_compress",
        "semantic",
        "om_device_type",
    }
)

# 同列多 filter 时的优先级（越大越优先）
_SOURCE_PRIORITY: dict[str, int] = {
    "device_station_map": 40,
    "fcb_compress": 30,
    "fcb_layer0": 20,
    "om_device_type": 35,
    "semantic": 10,
}

# 不含 station_id：事实表遗留主键列禁止强制改写/注入；type 供运维仪器类型
_FORCE_COLUMNS = frozenset({"name", "project_name", "station_name", "area", "type"})

# 事实表清洗遗留联合主键列：生成 SQL 后一律剥掉过滤谓词
_LEGACY_FACT_PK_COLUMNS = ("station_id", "data_id")
_FCB_MARK_RE = re.compile(r"^[A-Za-z]+\d+-\d+[A-Za-z]*$")


def _sql_string_literal(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _format_values_list(values: list[Any]) -> str:
    return ",".join(_sql_string_literal(v) for v in values)


def _normalize_filter(raw: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    column = str(raw.get("column") or "").strip().lower()
    if column not in _FORCE_COLUMNS:
        return None
    source = str(raw.get("source") or "").strip()
    if source not in _AUTHORITATIVE_SOURCES:
        return None
    op = str(raw.get("op") or "=").strip().lower()
    if op not in {"=", "in"}:
        return None
    value = raw.get("value")
    table = str(raw.get("table") or "").strip()
    if op == "in":
        if isinstance(value, list):
            values = [v for v in value if v is not None and str(v).strip() != ""]
        elif value is None or str(value).strip() == "":
            values = []
        else:
            values = [value]
        if not values:
            # 空名单（如 gnss 占位）不改写，避免 IN ()
            return None
        return {
            "table": table,
            "column": column,
            "op": "in",
            "values": values,
            "source": source,
        }
    if value is None or str(value).strip() == "":
        return None
    return {
        "table": table,
        "column": column,
        "op": "=",
        "values": [value],
        "source": source,
    }


def _pick_filters(filters: list[Any]) -> list[dict[str, Any]]:
    """按列去重，保留高优先级 authoritative filter。"""
    best: dict[str, dict[str, Any]] = {}
    for raw in filters or []:
        item = _normalize_filter(raw if isinstance(raw, dict) else {})
        if item is None:
            continue
        key = item["column"]
        prev = best.get(key)
        if prev is None or _SOURCE_PRIORITY.get(item["source"], 0) >= _SOURCE_PRIORITY.get(
            prev["source"], 0
        ):
            best[key] = item
    # 稳定顺序：area → name/project_name → station_name → type（运维）
    order = {"area": 0, "name": 1, "project_name": 2, "station_name": 3, "type": 4}
    return sorted(best.values(), key=lambda x: (order.get(x["column"], 9), x["column"]))


def _build_predicate(col_ref: str, item: dict[str, Any]) -> str:
    if item["op"] == "in":
        return f"{col_ref} IN ({_format_values_list(item['values'])})"
    return f"{col_ref} = {_sql_string_literal(item['values'][0])}"


def _match_span_end_for_in(sql: str, open_paren_idx: int) -> int | None:
    """从 IN( 的 '(' 下标起，找到配对的 ')'。"""
    depth = 0
    in_str = False
    i = open_paren_idx
    while i < len(sql):
        ch = sql[i]
        if in_str:
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            i += 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


_COL_IN_RE_TMPL = r"(?is)(?:\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\.\s*)?{col}\s+IN\s*\("
_COL_EQ_RE_TMPL = r"(?is)(?:\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\.\s*)?{col}\s*=\s*'([^']*)'"
_COL_LIKE_RE_TMPL = (
    r"(?is)(?:\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\.\s*)?{col}\s+LIKE\s+"
    r"(?:CONCAT\s*\([^)]*\)|'[^']*')"
)


def _replace_column_predicate(sql: str, item: dict[str, Any]) -> tuple[str, bool]:
    """替换 SQL 中已有的该列 = / IN / LIKE 谓词；成功返回 (new_sql, True)。"""
    col = re.escape(item["column"])
    # 优先替换 IN
    in_re = re.compile(_COL_IN_RE_TMPL.format(col=col))
    m = in_re.search(sql)
    if m:
        open_idx = m.end() - 1  # points at '('
        close_idx = _match_span_end_for_in(sql, open_idx)
        if close_idx is not None:
            alias = m.group(1)
            col_ref = f"{alias}.{item['column']}" if alias else item["column"]
            pred = _build_predicate(col_ref, item)
            return sql[: m.start()] + pred + sql[close_idx + 1 :], True

    # 再替换 = / LIKE（区县常被放宽成 LIKE）
    for tmpl in (_COL_EQ_RE_TMPL, _COL_LIKE_RE_TMPL):
        eq_re = re.compile(tmpl.format(col=col))
        m2 = eq_re.search(sql)
        if m2:
            alias = m2.group(1)
            col_ref = f"{alias}.{item['column']}" if alias else item["column"]
            # IN 名单用 IN；单值用 =
            if item["op"] == "in":
                pred = _build_predicate(col_ref, item)
            else:
                pred = _build_predicate(col_ref, {**item, "op": "="})
            return sql[: m2.start()] + pred + sql[m2.end() :], True
    return sql, False


def _find_table_alias(sql: str, table: str) -> str | None:
    if not table:
        return None
    t = re.escape(table)
    patterns = (
        rf"(?is)\b{t}\s+AS\s+([a-zA-Z_][a-zA-Z0-9_]*)\b",
        rf"(?is)\b{t}\s+([a-zA-Z_][a-zA-Z0-9_]*)\b",
    )
    for pat in patterns:
        m = re.search(pat, sql)
        if m:
            alias = m.group(1)
            # 避免把 JOIN/WHERE/ON 当别名
            if alias.lower() in {"as", "on", "where", "join", "left", "right", "inner", "outer", "cross"}:
                continue
            return alias
    # FROM t_station 无别名
    if re.search(rf"(?is)\b{t}\b", sql):
        return None
    return None


def _inject_predicate(sql: str, item: dict[str, Any]) -> tuple[str, bool]:
    """WHERE 中尚无该列条件时追加 AND 谓词。"""
    alias = _find_table_alias(sql, item.get("table") or "")
    if alias:
        col_ref = f"{alias}.{item['column']}"
    else:
        col_ref = item["column"]
    pred = _build_predicate(col_ref, item)

    where_m = re.search(r"(?is)\bWHERE\b", sql)
    if where_m:
        # 插到 WHERE 后第一个条件前用 AND 拼接：追加在 WHERE 子句末尾（ORDER/GROUP/LIMIT 之前）
        tail_re = re.compile(
            r"(?is)\b(GROUP\s+BY|ORDER\s+BY|LIMIT|OFFSET|HAVING|UNION|INTERSECT|EXCEPT)\b"
        )
        start = where_m.end()
        tail_m = tail_re.search(sql, start)
        end = tail_m.start() if tail_m else len(sql)
        where_body = sql[start:end].rstrip()
        if where_body:
            injected = sql[:start] + " " + where_body + " AND " + pred + " " + sql[end:]
        else:
            injected = sql[:start] + " " + pred + " " + sql[end:]
        return injected, True

    # 无 WHERE：在 ORDER/GROUP/LIMIT 前插入
    tail_re = re.compile(
        r"(?is)\b(GROUP\s+BY|ORDER\s+BY|LIMIT|OFFSET|HAVING|UNION|INTERSECT|EXCEPT)\b"
    )
    tail_m = tail_re.search(sql)
    if tail_m:
        return sql[: tail_m.start()].rstrip() + " WHERE " + pred + " " + sql[tail_m.start() :], True
    return sql.rstrip() + " WHERE " + pred, True


def strip_legacy_fact_pk_predicates(sql: str) -> tuple[str, list[str]]:
    """剥掉事实表遗留主键列 ``station_id`` / ``data_id`` 的 WHERE 谓词（= / IN）。"""
    if not sql:
        return sql, []
    rewritten = sql
    notes: list[str] = []
    for col in _LEGACY_FACT_PK_COLUMNS:
        while True:
            rewritten2, removed = _remove_column_predicate(rewritten, col)
            if not removed:
                break
            rewritten = rewritten2
            notes.append(f"strip_legacy_pk:{col}")
    return rewritten, notes


def _remove_column_predicate(sql: str, column: str) -> tuple[str, bool]:
    """删除 SQL 中该列的 = / IN 谓词，并清理多余 AND/OR/WHERE。"""
    col = re.escape(column)

    in_re = re.compile(_COL_IN_RE_TMPL.format(col=col))
    m = in_re.search(sql)
    if m:
        open_idx = m.end() - 1
        close_idx = _match_span_end_for_in(sql, open_idx)
        if close_idx is not None:
            return _excise_predicate_span(sql, m.start(), close_idx + 1), True

    eq_re = re.compile(_COL_EQ_RE_TMPL.format(col=col))
    m2 = eq_re.search(sql)
    if m2:
        return _excise_predicate_span(sql, m2.start(), m2.end()), True
    return sql, False


def _excise_predicate_span(sql: str, start: int, end: int) -> str:
    """去掉 [start,end) 谓词，并吞掉紧邻的 AND/OR；避免留下空 WHERE。"""
    left = sql[:start]
    right = sql[end:]

    right_m = re.match(r"(?is)\s+(AND|OR)\b\s*", right)
    if right_m:
        right = right[right_m.end() :]
        return (left.rstrip() + " " + right.lstrip()) if right.lstrip() else left.rstrip() + right

    left_m = re.search(r"(?is)\s+(AND|OR)\s*$", left)
    if left_m:
        left = left[: left_m.start()]
        return left.rstrip() + ((" " + right.lstrip()) if right.lstrip() else right)

    where_m = re.search(r"(?is)\bWHERE\s*$", left)
    if where_m:
        left = left[: where_m.start()]
        return left.rstrip() + ((" " + right.lstrip()) if right.lstrip() else right)

    return left.rstrip() + ((" " + right.lstrip()) if right.lstrip() else right)


def prefer_layer0_over_coverage_for_district(
    question: str | None,
    sql: str | None = None,
) -> bool:
    """区级汇总/对比：保留层位0名单即可，避免再灌全网 project_name IN。"""
    q = (question or "").strip()
    if q:
        try:
            from app.data_query_agent.scope_intent import infer_result_grain

            if infer_result_grain(q) == "district":
                return True
        except Exception:  # noqa: BLE001
            pass
        if re.search(r"哪些行政区|各区平均|按行政区", q):
            return True
    if sql and re.search(r"(?is)GROUP\s+BY\b[\s\S]{0,160}\barea\b", sql):
        return True
    return False


def _drop_coverage_when_layer0(filters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """有 fcb_layer0.station_name 时去掉 device_station_map 的 project_name/name。"""
    has_layer0 = any(
        f.get("source") == "fcb_layer0" and f.get("column") == "station_name" for f in filters
    )
    if not has_layer0:
        return filters
    return [
        f
        for f in filters
        if not (
            f.get("source") == "device_station_map"
            and f.get("column") in {"project_name", "name"}
        )
    ]


def _engineering_site_device(sql: str) -> str | None:
    low = (sql or "").lower()
    if "t_data_wash_gnss" in low:
        return "gnss"
    if "t_data_wash_qxz" in low:
        return "qxz"
    return None


def rewrite_engineering_site_join(sql: str) -> tuple[str, list[str]]:
    """GNSS / 气象：把错误或半对 JOIN 改成 wash_t_station_join_sql（等值或站码 OR）。

    覆盖：
    1) ``wash.project_name = t_station.name``（误用工程总名）；
    2) ``wash.station_name = t_station.name``（缺站码回退，如 F2-望京 vs F2(望京)）；
    3) ``wash.station_name = t_station.code``（模型臆造 code 列，不在 JOIN 白名单）。
    已是权威 OR/站码形式时不重复改写。
    """
    from app.analysis_agent.deterministics.coverage import wash_t_station_join_sql

    notes: list[str] = []
    rewritten = sql or ""
    device = _engineering_site_device(rewritten)
    if not device or not rewritten:
        return rewritten, notes
    table = f"t_data_wash_{device}"
    wash_alias = _find_table_alias(rewritten, table) or table
    st_alias = _find_table_alias(rewritten, "t_station") or "t_station"
    new_on = wash_t_station_join_sql(wash_alias, st_alias, device)
    compact = re.sub(r"\s+", "", rewritten)
    if re.sub(r"\s+", "", new_on) in compact:
        return rewritten, notes
    patterns = [
        # 误用 project_name
        rf"{re.escape(wash_alias)}\.project_name\s*=\s*{re.escape(st_alias)}\.name",
        rf"{re.escape(st_alias)}\.name\s*=\s*{re.escape(wash_alias)}\.project_name",
        rf"{re.escape(table)}\.project_name\s*=\s*t_station\.name",
        rf"t_station\.name\s*=\s*{re.escape(table)}\.project_name",
        # 半对：station_name 等值（无站码 OR）
        rf"{re.escape(wash_alias)}\.station_name\s*=\s*{re.escape(st_alias)}\.name",
        rf"{re.escape(st_alias)}\.name\s*=\s*{re.escape(wash_alias)}\.station_name",
        rf"{re.escape(table)}\.station_name\s*=\s*t_station\.name",
        rf"t_station\.name\s*=\s*{re.escape(table)}\.station_name",
        # 臆造 t_station.code（校验会报 join key not in whitelist）
        rf"{re.escape(wash_alias)}\.station_name\s*=\s*{re.escape(st_alias)}\.code",
        rf"{re.escape(st_alias)}\.code\s*=\s*{re.escape(wash_alias)}\.station_name",
        rf"{re.escape(table)}\.station_name\s*=\s*t_station\.code",
        rf"t_station\.code\s*=\s*{re.escape(table)}\.station_name",
        rf"{re.escape(wash_alias)}\.project_name\s*=\s*{re.escape(st_alias)}\.code",
        rf"{re.escape(st_alias)}\.code\s*=\s*{re.escape(wash_alias)}\.project_name",
        rf"{re.escape(table)}\.project_name\s*=\s*t_station\.code",
        rf"t_station\.code\s*=\s*{re.escape(table)}\.project_name",
    ]
    for pat in patterns:
        new_sql, n = re.subn(rf"(?is){pat}", new_on, rewritten, count=1)
        if n:
            rewritten = new_sql
            notes.append(f"rewrite_site_join:{device}")
            break
    return rewritten, notes


def strip_engineering_project_name_filters(sql: str) -> tuple[str, list[str]]:
    """GNSS / 气象 project_name 是工程总名，去掉按该列锁站的谓词。"""
    rewritten = sql or ""
    if not _engineering_site_device(rewritten):
        return rewritten, []
    notes: list[str] = []
    while True:
        rewritten2, removed = _remove_column_predicate(rewritten, "project_name")
        if not removed:
            break
        rewritten = rewritten2
        notes.append("strip_engineering_project_name")
    return rewritten, notes


def _confirmed_site(confirmed_scope: dict[str, Any] | None) -> str:
    if not isinstance(confirmed_scope, dict):
        return ""
    return str(
        confirmed_scope.get("station_name")
        or confirmed_scope.get("station_id")
        or ""
    ).strip()


def _site_code(name: str) -> str:
    from app.analysis_agent.deterministics.coverage import site_code

    return site_code(name)


def _filter_values(item: dict[str, Any]) -> list[Any]:
    op = str(item.get("op") or "=").strip().lower()
    value = item.get("value")
    if op == "in" and isinstance(value, list):
        return [v for v in value if v is not None and str(v).strip() != ""]
    if value is None or str(value).strip() == "":
        return []
    return [value]


def _clip_filter_to_site(item: dict[str, Any], site: str) -> dict[str, Any]:
    values = _filter_values(item)
    kept = [v for v in values if str(v).strip() == site]
    if not kept:
        kept = [site]
    cloned = dict(item)
    if len(kept) == 1:
        cloned["op"] = "="
        cloned["value"] = kept[0]
    else:
        cloned["op"] = "in"
        cloned["value"] = kept
    return cloned


def sanitize_confirmed_site_suggested_filters(
    filters: list[Any] | None,
    *,
    confirmed_scope: dict[str, Any] | None = None,
    drop_layer0: bool = False,
) -> list[Any]:
    """单站锁场：project_name 收到已确认站点；层位0 标必须同站码，禁止串周村标到后辛房。"""
    raw = list(filters or [])
    site = _confirmed_site(confirmed_scope)
    site_c = _site_code(site) if site else ""
    out: list[Any] = []
    for item in raw:
        if not isinstance(item, dict):
            out.append(item)
            continue
        source = str(item.get("source") or "").strip()
        column = str(item.get("column") or "").strip().lower()
        if drop_layer0 and source == "fcb_layer0":
            continue
        if site and source == "fcb_layer0" and column == "station_name":
            values = _filter_values(item)
            kept = [
                v
                for v in values
                if _site_code(str(v)) == site_c and site_c
            ]
            if not kept:
                continue
            cloned = dict(item)
            if len(kept) == 1:
                cloned["op"] = "="
                cloned["value"] = kept[0]
            else:
                cloned["op"] = "in"
                cloned["value"] = kept
            out.append(cloned)
            continue
        if site and column in {"project_name", "name"} and source in {
            "device_station_map",
            "semantic",
        }:
            out.append(_clip_filter_to_site(item, site))
            continue
        if (
            site
            and drop_layer0
            and column == "station_name"
            and source in {"device_station_map", "semantic"}
        ):
            out.append(_clip_filter_to_site(item, site))
            continue
        out.append(item)
    return out


def _in_list_literals(sql: str, open_idx: int, close_idx: int) -> list[str]:
    return re.findall(r"'([^']*)'", sql[open_idx : close_idx + 1])


def strip_foreign_fcb_mark_predicates(
    sql: str,
    confirmed_scope: dict[str, Any] | None,
) -> tuple[str, list[str]]:
    """缓存 SQL 里别站的 F8-10 等代表标不得 AND 进当前站。"""
    site = _confirmed_site(confirmed_scope)
    site_c = _site_code(site) if site else ""
    if not sql or not site_c:
        return sql or "", []
    rewritten = sql
    notes: list[str] = []
    while True:
        in_re = re.compile(_COL_IN_RE_TMPL.format(col="station_name"))
        m = in_re.search(rewritten)
        if m:
            open_idx = m.end() - 1
            close_idx = _match_span_end_for_in(rewritten, open_idx)
            if close_idx is not None:
                values = _in_list_literals(rewritten, open_idx, close_idx)
                markish = [v for v in values if _FCB_MARK_RE.match(str(v).strip())]
                foreign = [v for v in markish if _site_code(v) != site_c]
                if foreign:
                    rewritten = _excise_predicate_span(rewritten, m.start(), close_idx + 1)
                    notes.append("strip_foreign_fcb_mark:station_name")
                    continue
        eq_re = re.compile(_COL_EQ_RE_TMPL.format(col="station_name"))
        m2 = eq_re.search(rewritten)
        if m2:
            val = str(m2.group(2) or "").strip()
            if _FCB_MARK_RE.match(val) and _site_code(val) != site_c:
                rewritten = _excise_predicate_span(rewritten, m2.start(), m2.end())
                notes.append("strip_foreign_fcb_mark:station_name")
                continue
        break
    return rewritten, notes


def rewrite_sql_with_suggested_filters(
    sql: str,
    suggested_filters: list[Any] | None,
    *,
    question: str | None = None,
    prefer_layer0_over_coverage: bool | None = None,
    confirmed_scope: dict[str, Any] | None = None,
    drop_layer0: bool = False,
) -> tuple[str, list[str]]:
    """
    用 SchemaLink.suggested_filters 强制对齐 SQL 中的范围谓词。

    - 已有 ``col IN (...)`` / ``=`` / ``LIKE``：替换为权威名单或等值；
    - 缺失：在 WHERE 中追加；
    - 空 IN（如 gnss 占位）：跳过，不生成 ``IN ()``；
    - 始终剥掉事实表遗留主键 ``station_id`` / ``data_id`` 过滤谓词。
    - GNSS / 气象：改写 JOIN，并去掉错误的 project_name 锁站。
    - 区级汇总：有层位0 时跳过全网 coverage project_name（避免冗余大 IN）。
    """
    notes: list[str] = []
    rewritten = sql or ""
    rewritten, join_notes = rewrite_engineering_site_join(rewritten)
    notes.extend(join_notes)
    rewritten, strip_pn = strip_engineering_project_name_filters(rewritten)
    notes.extend(strip_pn)
    if confirmed_scope:
        suggested_filters = sanitize_confirmed_site_suggested_filters(
            suggested_filters,
            confirmed_scope=confirmed_scope,
            drop_layer0=drop_layer0,
        )
        rewritten, mark_notes = strip_foreign_fcb_mark_predicates(
            rewritten, confirmed_scope
        )
        notes.extend(mark_notes)

    if rewritten and suggested_filters:
        picked = _pick_filters(list(suggested_filters))
        drop_cov = prefer_layer0_over_coverage
        if drop_cov is None:
            drop_cov = prefer_layer0_over_coverage_for_district(question, rewritten)
        if drop_cov:
            before_n = len(picked)
            picked = _drop_coverage_when_layer0(picked)
            if len(picked) < before_n:
                notes.append("suggested_filter_skip:device_station_map:prefer_layer0_district")
        for item in picked:
            rewritten2, replaced = _replace_column_predicate(rewritten, item)
            if replaced:
                rewritten = rewritten2
                notes.append(
                    f"suggested_filter_replace:{item['source']}:{item['column']}:{item['op']}:{len(item['values'])}"
                )
                continue
            rewritten3, injected = _inject_predicate(rewritten, item)
            if injected:
                rewritten = rewritten3
                notes.append(
                    f"suggested_filter_inject:{item['source']}:{item['column']}:{item['op']}:{len(item['values'])}"
                )

    stripped, strip_notes = strip_legacy_fact_pk_predicates(rewritten)
    return stripped, notes + strip_notes


def suggested_filters_from_parsed_intent(parsed_intent: dict[str, Any] | None) -> list[Any]:
    if not isinstance(parsed_intent, dict):
        return []
    linked = parsed_intent.get("linked_schema")
    if not isinstance(linked, dict):
        return []
    filters = linked.get("suggested_filters")
    return list(filters) if isinstance(filters, list) else []


def sanitize_hud_series_suggested_filters(
    filters: list[Any] | None,
    *,
    confirmed_scope: dict[str, Any] | None = None,
) -> list[Any]:
    """HUD 时序：去掉层位0代表标强改写；单站时把 project_name 收成已确认站点。"""
    return sanitize_confirmed_site_suggested_filters(
        filters,
        confirmed_scope=confirmed_scope,
        drop_layer0=True,
    )
