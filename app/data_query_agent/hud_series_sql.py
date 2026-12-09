"""HUD 时序：确定性 PostgreSQL SQL（窗内原始点 / 区市日均），不走 LLM。

与 period_sql 共用站点与时间窗解析；分层标按场地全部监测设备出线，
不用层位 0 代表标过滤（避免一条曲线冒充全场）。
"""

from __future__ import annotations

from typing import Any

from app.analysis_agent.deterministics.coverage import (
    canonical_from_wash,
    uses_station_name_site_key,
    wash_coverage_predicate,
    wash_t_station_join_sql,
)
from app.core.config import get_app_config
from app.data_query_agent.catalog import LibraryDef
from app.data_query_agent.period_sql import (
    _device_type,
    _period_bounds,
    _station_projects,
    _wash_table,
    _ident,
)
from app.data_query_agent.scope_intent import ScopeIntentResult
from app.nl2sql.executor import SQLExecutor


def _series_cols(library: LibraryDef, query: str = "") -> list[str]:
    from app.data_query_agent.acquire import wants_elevation_period_only
    from app.data_query_agent.catalog import ELEVATION_PHYSICAL, library_has_elevation

    if wants_elevation_period_only(query) and library_has_elevation(library):
        return [_ident(ELEVATION_PHYSICAL, kind="列名")]
    cols = [m.id for m in (library.series_metrics or ()) if m.id]
    if not cols and library.series_column:
        cols = [library.series_column]
    if not cols and library.core_metric:
        cols = [library.core_metric]
    return [_ident(c, kind="列名") for c in cols]


def _series_row_limit(max_rows: int) -> int:
    """时序行数远大于列表；按 HUD 点数 × 站数放宽，避免被列表 LIMIT 截断。"""
    cfg = get_app_config().data_query_agent
    pts = max(1, int(getattr(cfg, "hud_max_points_per_station", 200) or 200))
    stations = max(1, int(getattr(cfg, "hud_max_stations", 50) or 50))
    return max(int(max_rows), pts * min(stations, 32), 500)


def build_hud_series_sql(
    library: LibraryDef,
    scope: ScopeIntentResult,
    *,
    grain: str,
    max_rows: int,
    query: str = "",
) -> tuple[str, dict[str, Any]]:
    """按 grain 生成 HUD 时序 SQL（须已有区间时间窗）。"""
    table = _wash_table(library)
    cols = _series_cols(library, query=query)
    if not cols:
        raise ValueError("hud_series_column_missing")
    t_start, t_end = _period_bounds(scope)
    device = _device_type(library)
    projects = _station_projects(library, scope)
    district = str((scope.confirmed_scope or {}).get("district") or "").strip()
    limit = _series_row_limit(max_rows)
    params: dict[str, Any] = {"t_start": t_start, "t_end": t_end, "limit": limit}

    metric_not_null = " OR ".join(f"f.{c} IS NOT NULL" for c in cols)
    where: list[str] = [
        f"({metric_not_null})",
        "f.data_time >= :t_start",
        "f.data_time <= :t_end",
    ]
    if projects:
        where.append(wash_coverage_predicate("f", device, projects, params))

    join_on = wash_t_station_join_sql("f", "s", device)
    area_pred = ""
    if district:
        params["area"] = district
        area_pred = " AND s.area = CAST(:area AS text)"

    g = (grain or "station").strip().lower()
    if g in ("station", "station_series"):
        if uses_station_name_site_key(device):
            select_ident = "f.station_name AS station_id, f.station_name AS station_name"
        else:
            select_ident = (
                "f.project_name AS project_name, "
                "f.station_name AS device_name, "
                "f.station_name AS station_id"
            )
        metric_select = ", ".join(f"f.{c} AS {c}" for c in cols)
        sql = (
            f"SELECT {select_ident}, {metric_select}, f.data_time AS data_time "
            f"FROM {table} f "
            f"LEFT JOIN t_station s ON {join_on} "
            f"WHERE {' AND '.join(where)}{area_pred} "
            f"ORDER BY f.station_name, f.data_time ASC NULLS LAST "
            f"LIMIT :limit"
        )
        return sql, params

    if g == "district":
        metric_select = ", ".join(f"AVG(f.{c}) AS {c}" for c in cols)
        # 区平均必须带区过滤或全市各区；有 district 时只出该区。
        sql = (
            f"SELECT s.area AS area, date_trunc('day', f.data_time) AS data_time, "
            f"{metric_select} "
            f"FROM {table} f "
            f"INNER JOIN t_station s ON {join_on} "
            f"WHERE {' AND '.join(where)}{area_pred} "
            f"AND s.area IS NOT NULL AND btrim(s.area::text) <> '' "
            f"GROUP BY s.area, date_trunc('day', f.data_time) "
            f"ORDER BY s.area, data_time ASC NULLS LAST "
            f"LIMIT :limit"
        )
        return sql, params

    if g == "city":
        metric_select = ", ".join(f"AVG(f.{c}) AS {c}" for c in cols)
        sql = (
            f"SELECT date_trunc('day', f.data_time) AS data_time, {metric_select} "
            f"FROM {table} f "
            f"WHERE {' AND '.join(where)} "
            f"GROUP BY date_trunc('day', f.data_time) "
            f"ORDER BY data_time ASC NULLS LAST "
            f"LIMIT :limit"
        )
        return sql, params

    raise ValueError(f"hud_series_grain_unsupported:{grain}")


async def fetch_hud_series(
    library: LibraryDef,
    scope: ScopeIntentResult,
    *,
    grain: str,
    max_rows: int,
    query: str = "",
    executor: SQLExecutor | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    sql, params = build_hud_series_sql(
        library, scope, grain=grain, max_rows=max_rows, query=query
    )
    exe = executor or SQLExecutor()
    rows = await exe.execute(sql, params)
    device = _device_type(library)
    out: list[dict[str, Any]] = []
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        if (grain or "").strip().lower() in ("station", "station_series") and uses_station_name_site_key(
            device
        ):
            st = str(row.get("station_name") or row.get("station_id") or "").strip()
            canon = canonical_from_wash(device, station_name=st)
            if canon:
                row["station_id"] = canon
                row["station_name"] = canon
        out.append(row)
    return sql, out
