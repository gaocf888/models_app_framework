"""周期窗列表：确定性 PostgreSQL SQL（窗末 − 窗初），不走 LLM / QUALIFY。

与报告/NL2SQL 口径一致：Δ = 末 − 初；Δ<0 沉降，Δ>0 回弹。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.analysis_agent.deterministics.coverage import (
    canonical_from_wash,
    canonical_project,
    load_device_projects_by_type,
    normalize_site_key,
    uses_station_name_site_key,
    wash_coverage_predicate,
    wash_t_station_join_sql,
)
from app.data_query_agent.catalog import (
    ELEVATION_PERIOD_KEY,
    ELEVATION_PHYSICAL,
    LibraryDef,
    library_has_elevation,
)
from app.data_query_agent.scope_intent import ScopeIntentResult
from app.nl2sql.executor import SQLExecutor

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_WASH_TABLE_RE = re.compile(r"^t_data_wash_[a-z0-9_]+$")


def _ident(name: str, *, kind: str = "identifier") -> str:
    s = (name or "").strip().lower()
    if not _IDENT_RE.match(s):
        raise ValueError(f"非法{kind}: {name}")
    return s


def _wash_table(library: LibraryDef) -> str:
    table = _ident(library.table, kind="表名")
    if not _WASH_TABLE_RE.match(table):
        raise ValueError(f"库表不在白名单: {library.table}")
    return table


def _parse_bound(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value or "").strip()
    if not text:
        raise ValueError("period_window_missing")
    text = text.replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:26], fmt)
        except ValueError:
            continue
    raise ValueError(f"period_window_invalid:{text}")


def _period_bounds(scope: ScopeIntentResult) -> tuple[datetime, datetime]:
    """asyncpg 绑定 timestamp 必须用 datetime，不能传 '2026-09-19 00:00:00' 字符串。"""
    win = scope.annual_window or {}
    return _parse_bound(win.get("start")), _parse_bound(win.get("end"))


def _device_type(library: LibraryDef) -> str:
    return (library.device_type or library.id or "").strip().lower()


def _station_projects(library: LibraryDef, scope: ScopeIntentResult) -> list[str]:
    cs = scope.confirmed_scope or {}
    raw = str(cs.get("station_name") or cs.get("station_id") or "").strip()
    device = _device_type(library)
    if not raw:
        if uses_station_name_site_key(device):
            return list(load_device_projects_by_type().get(device, ()))
        return []
    canon = canonical_from_wash(device, station_name=raw, project_name=raw) or (
        canonical_project(raw, device) or raw
    )
    out: list[str] = []
    for name in (canon, raw):
        if name and name not in out:
            out.append(name)
    return out


def _window_end_aux_columns(library: LibraryDef, core: str) -> list[str]:
    """窗末行辅助物理列：地下水 elevation 与 deep 同一套 rn_desc / rn_asc。"""
    if core == ELEVATION_PHYSICAL or not library_has_elevation(library):
        return []
    return [_ident(ELEVATION_PHYSICAL, kind="列名")]


def _rep_marks(library: LibraryDef, projects: list[str]) -> list[str]:
    """仅分层标周期变化用层位 0 代表标；其它监测方式返回空（按全部设备）。"""
    if _device_type(library) != "fcb":
        return []
    from app.data_query_agent.browse import representative_mark_pairs

    pairs = representative_mark_pairs(library)
    if not pairs:
        return []
    if not projects:
        return [mark for _project, mark in pairs]
    wanted = {normalize_site_key(p) for p in projects}
    codes = {p.split("(", 1)[0].upper() for p in projects if p}
    marks: list[str] = []
    for project, mark in pairs:
        if normalize_site_key(project) in wanted:
            marks.append(mark)
            continue
        code = project.split("(", 1)[0].upper()
        if code in codes:
            marks.append(mark)
    return marks


def build_period_list_sql(
    library: LibraryDef,
    scope: ScopeIntentResult,
    *,
    max_rows: int,
    query: str = "",
) -> tuple[str, dict[str, Any]]:
    """窗内最早/最晚各一行，周期差 = 窗末 − 窗初。PostgreSQL ROW_NUMBER，不用 QUALIFY。

    差值列使用 ``period_key``（如 period_settle_mm），不再复用 annual_key，
    避免「本月」结果展示成「年沉降」。对外：Δ<0 沉降，Δ>0 回弹。
    地下水默认同时给出 elevation 窗末值与 period_elevation（同套 rn）；
    问句只要水位标高变化时，窗列改用 elevation，不再带埋深。
    """
    from app.data_query_agent.acquire import wants_elevation_period_only

    table = _wash_table(library)
    elev_only = wants_elevation_period_only(query) and library_has_elevation(library)
    if elev_only:
        col = _ident(ELEVATION_PHYSICAL, kind="列名")
        core_alias = col
        delta_alias = _ident(ELEVATION_PERIOD_KEY, kind="列名")
    else:
        col = _ident(library.core_metric or "total_settle", kind="列名")
        core_alias = _ident(
            (library.core_metrics[0].id if library.core_metrics else library.core_metric) or col,
            kind="列名",
        )
        delta_alias = _ident(
            library.period_key or "period_settle_mm",
            kind="列名",
        )
    t_start, t_end = _period_bounds(scope)
    device = _device_type(library)
    projects = _station_projects(library, scope)
    marks = _rep_marks(library, projects)
    district = str((scope.confirmed_scope or {}).get("district") or "").strip()
    limit = max(1, int(max_rows))
    # 周期列表一律按监测设备 station_name；分层标靠 :rep_marks 收成代表标。
    grain = "station_name"

    inner: list[str] = [
        f"f.{col} IS NOT NULL",
        "f.data_time >= :t_start",
        "f.data_time <= :t_end",
    ]
    params: dict[str, Any] = {"t_start": t_start, "t_end": t_end, "limit": limit}
    if projects:
        inner.append(wash_coverage_predicate("f", device, projects, params))
    if marks:
        inner.append("f.station_name = ANY(:rep_marks)")
        params["rep_marks"] = marks
    area_pred = ""
    if district:
        params["area"] = district
        area_pred = " AND s.area = CAST(:area AS text)"
    join_on = wash_t_station_join_sql("w", "s", device)

    if uses_station_name_site_key(device):
        ident_select = "w.station_name AS station_id, w.station_name AS station_name"
        group_by = "w.station_name, s.area"
    else:
        ident_select = (
            "w.project_name AS project_name, "
            "w.station_name AS device_name, "
            "w.station_name AS station_id"
        )
        group_by = "w.project_name, w.station_name, s.area"
    aux_cols = _window_end_aux_columns(library, col)
    inner_aux = (", " + ", ".join(f"f.{c}" for c in aux_cols)) if aux_cols else ""
    outer_aux_parts: list[str] = []
    for aux in aux_cols:
        aux_delta = _ident(ELEVATION_PERIOD_KEY, kind="列名")
        outer_aux_parts.append(
            f"MAX(CASE WHEN w.rn_desc = 1 THEN w.{aux} END) AS {aux}"
        )
        outer_aux_parts.append(
            f"(MAX(CASE WHEN w.rn_desc = 1 THEN w.{aux} END) - "
            f"MAX(CASE WHEN w.rn_asc = 1 THEN w.{aux} END)) AS {aux_delta}"
        )
    outer_aux = (", " + ", ".join(outer_aux_parts)) if outer_aux_parts else ""
    sql = (
        # Δ = 窗末(rn_desc) − 窗初(rn_asc)；有符号：负=沉降倾向，正=回弹
        # 地下水 elevation 与 deep 同一套 rn，额外给出 period_elevation。
        f"SELECT {ident_select}, s.area AS area, "
        f"MAX(CASE WHEN w.rn_desc = 1 THEN w.v END) AS {core_alias}, "
        f"(MAX(CASE WHEN w.rn_desc = 1 THEN w.v END) - MAX(CASE WHEN w.rn_asc = 1 THEN w.v END)) "
        f"AS {delta_alias}"
        f"{outer_aux}, "
        f"MAX(CASE WHEN w.rn_desc = 1 THEN w.data_time END) AS data_time "
        f"FROM ("
        f"SELECT f.project_name, f.station_name, f.data_time, f.{col} AS v"
        f"{inner_aux}, "
        f"ROW_NUMBER() OVER (PARTITION BY f.{grain} ORDER BY f.data_time ASC) AS rn_asc, "
        f"ROW_NUMBER() OVER (PARTITION BY f.{grain} ORDER BY f.data_time DESC) AS rn_desc "
        f"FROM {table} f "
        f"WHERE {' AND '.join(inner)}"
        f") w "
        f"LEFT JOIN t_station s ON {join_on} "
        f"WHERE (w.rn_asc = 1 OR w.rn_desc = 1){area_pred} "
        f"GROUP BY {group_by} "
        f"ORDER BY ABS("
        f"MAX(CASE WHEN w.rn_desc = 1 THEN w.v END) - MAX(CASE WHEN w.rn_asc = 1 THEN w.v END)"
        f") DESC NULLS LAST, w.station_name "
        f"LIMIT :limit"
    )
    return sql, params


async def fetch_period_list(
    library: LibraryDef,
    scope: ScopeIntentResult,
    *,
    max_rows: int,
    query: str = "",
    executor: SQLExecutor | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    sql, params = build_period_list_sql(library, scope, max_rows=max_rows, query=query)
    exe = executor or SQLExecutor()
    rows = await exe.execute(sql, params)
    device = _device_type(library)
    out: list[dict[str, Any]] = []
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        if uses_station_name_site_key(device):
            st = str(row.get("station_name") or row.get("station_id") or "").strip()
            canon = canonical_from_wash(device, station_name=st)
            if canon:
                row["station_id"] = canon
                row["station_name"] = canon
        out.append(row)
    return sql, out
