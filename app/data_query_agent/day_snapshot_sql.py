"""日历日快照列表：确定性 SQL，日内每监测设备取 data_time 最大一行。

覆盖 day_cur_* / day_YYYY_* / today 等「某日最新」问句，避免 LLM 双 ORDER BY 与错误日窗。
"""

from __future__ import annotations

from typing import Any

from app.analysis_agent.deterministics.coverage import (
    canonical_from_wash,
    uses_station_name_site_key,
    wash_coverage_predicate,
    wash_t_station_join_sql,
)
from app.data_query_agent.catalog import LibraryDef
from app.data_query_agent.period_sql import (
    _device_type,
    _ident,
    _period_bounds,
    _station_projects,
    _wash_table,
)
from app.data_query_agent.scope_intent import ScopeIntentResult
from app.nl2sql.executor import SQLExecutor


def build_day_snapshot_list_sql(
    library: LibraryDef,
    scope: ScopeIntentResult,
    *,
    max_rows: int,
) -> tuple[str, dict[str, Any]]:
    """日窗内 DISTINCT ON (station_name) 取最新一行；外层可按 |core| 排序。"""
    table = _wash_table(library)
    col = _ident(library.core_metric or "total_settle", kind="列名")
    core_alias = _ident(
        (library.core_metrics[0].id if library.core_metrics else library.core_metric)
        or col,
        kind="列名",
    )
    t_start, t_end = _period_bounds(scope)
    device = _device_type(library)
    projects = _station_projects(library, scope)
    district = str((scope.confirmed_scope or {}).get("district") or "").strip()
    limit = max(1, int(max_rows))

    where: list[str] = [
        f"f.{col} IS NOT NULL",
        "f.data_time >= :t_start",
        "f.data_time <= :t_end",
    ]
    params: dict[str, Any] = {"t_start": t_start, "t_end": t_end, "limit": limit}
    if projects:
        where.append(wash_coverage_predicate("f", device, projects, params))

    join_on = wash_t_station_join_sql("f", "s", device)
    area_pred = ""
    if district:
        params["area"] = district
        area_pred = " AND s.area = CAST(:area AS text)"

    if uses_station_name_site_key(device):
        select_ident = "f.station_name AS station_id, f.station_name AS station_name"
    else:
        select_ident = (
            "f.project_name AS project_name, "
            "f.station_name AS device_name, "
            "f.station_name AS station_id"
        )

    inner_sql = (
        f"SELECT DISTINCT ON (f.station_name) "
        f"{select_ident}, s.area AS area, "
        f"f.{col} AS {core_alias}, f.data_time AS data_time "
        f"FROM {table} f "
        f"LEFT JOIN t_station s ON {join_on} "
        f"WHERE {' AND '.join(where)}{area_pred} "
        f"ORDER BY f.station_name, f.data_time DESC NULLS LAST"
    )
    sql = (
        f"SELECT * FROM ({inner_sql}) snap "
        f"ORDER BY ABS(snap.{core_alias}) DESC NULLS LAST, snap.station_id "
        f"LIMIT :limit"
    )
    return sql, params


async def fetch_day_snapshot_list(
    library: LibraryDef,
    scope: ScopeIntentResult,
    *,
    max_rows: int,
    executor: SQLExecutor | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    sql, params = build_day_snapshot_list_sql(library, scope, max_rows=max_rows)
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
