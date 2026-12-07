"""人工清洗一站一表 → 报告长表口径（endpoints / 时序 / probe）。

复用 ``calibrated_station_tables.yaml`` 与 browse 的时间/列名规则。
缺站缺标只跳过，禁止回落准实时；气象/GNSS 无清洗表时返回空。
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from app.analysis_agent.data_source import CALIBRATED_EMPTY_SQL_FILES
from app.analysis_agent.deterministics.coverage import (
    canonical_project,
    layer0_mark_keys,
    load_layered_marks,
    normalize_site_key,
    project_names,
    site_code,
)
from app.analysis_agent.deterministics.fcb_endpoints import resolved_sql_params
from app.analysis_agent.deterministics.site_display import lookup_site_display
from app.analysis_agent.period import PeriodValidationError, _parse_datetime
from app.core.logging import get_logger
from app.data_query_agent.calibrated_browse import (
    DATA_SOURCE_CALIBRATED,
    _devices_from_catalog,
    _library_cfg,
    _skip_columns,
    _suffixes,
    _time_expr,
    _time_nonempty_clause,
    build_column_catalog_sql,
    load_calibrated_table_config,
    lookup_calibrated_table,
)
from app.nl2sql.executor import SQLExecutor

logger = get_logger(__name__)

_CONCURRENCY = 8
_UNKNOWN_AREAS = frozenset({"", "未知", "未知区", "None", "null"})

# period_probe.has_paired 与 acquire.q_fcb_endpoints 共用一次全量扫表结果
_CACHE_ROWS = "_calibrated_fcb_endpoints_cache"
_CACHE_T_START = "_calibrated_fcb_endpoints_t_start"
_CACHE_T_END = "_calibrated_fcb_endpoints_t_end"
_CACHE_AREA = "_calibrated_fcb_endpoints_area"


def _endpoints_cache_window(resolved: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(resolved.get("t_start") or ""),
        str(resolved.get("t_end") or ""),
        str(resolved.get("area") or ""),
    )


def _store_endpoints_cache(resolved: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    t_start, t_end, area = _endpoints_cache_window(resolved)
    resolved[_CACHE_ROWS] = list(rows)
    resolved[_CACHE_T_START] = t_start
    resolved[_CACHE_T_END] = t_end
    resolved[_CACHE_AREA] = area


def _load_endpoints_cache(resolved: dict[str, Any]) -> list[dict[str, Any]] | None:
    cache = resolved.get(_CACHE_ROWS)
    if not isinstance(cache, list):
        return None
    t_start, t_end, area = _endpoints_cache_window(resolved)
    if (
        str(resolved.get(_CACHE_T_START) or "") == t_start
        and str(resolved.get(_CACHE_T_END) or "") == t_end
        and str(resolved.get(_CACHE_AREA) or "") == area
    ):
        return cache
    return None


def _bind_ts(value: Any, *, key: str) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"sql_bind_missing_{key}")
    try:
        return _parse_datetime(raw, as_end_date=False)
    except PeriodValidationError as exc:
        raise ValueError(f"sql_bind_invalid_{key}:{raw}") from exc


def _quote_ident(name: str) -> str:
    raw = (name or "").strip()
    if not raw:
        raise ValueError("empty_ident")
    return '"' + raw.replace('"', "") + '"'


def _f(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _match_device(
    devices: list[tuple[str, str]],
    wanted: str,
) -> str | None:
    """wanted=层位标名 → 物理列名。"""
    want = normalize_site_key(wanted).upper()
    if not want:
        return None
    by_display: dict[str, str] = {}
    for physical, display in devices:
        key = normalize_site_key(display).upper()
        by_display[key] = physical
        by_display[display.upper()] = physical
    if want in by_display:
        return by_display[want]
    # F10-7 vs f10_7
    compact = want.replace("_", "-")
    for key, physical in by_display.items():
        if key.replace("_", "-") == compact:
            return physical
    return None


async def _load_devices(
    executor: SQLExecutor,
    *,
    library_id: str,
    table: str,
) -> list[tuple[str, str]]:
    cfg = load_calibrated_table_config()
    lib_cfg = _library_cfg(library_id)
    schema = str(cfg.get("schema") or "public").strip() or "public"
    catalog_sql, catalog_params = build_column_catalog_sql(schema, table)
    col_rows = await executor.execute(catalog_sql, catalog_params)
    skip = _skip_columns(cfg, lib_cfg)
    suffixes = _suffixes(lib_cfg)
    return _devices_from_catalog(col_rows, skip=skip, suffixes=suffixes)


async def _fetch_station_matrix(
    executor: SQLExecutor,
    *,
    library_id: str,
    project_name: str,
    t_start: datetime,
    t_end: datetime,
    mark_names: list[str] | None = None,
) -> tuple[str, list[tuple[str, str]], list[dict[str, Any]]] | None:
    """返回 (table, devices_filtered, rows)。无表则 None。"""
    table = lookup_calibrated_table(library_id, project_name)
    if not table:
        # 再按站码碰一下 yaml 键
        code = site_code(project_name)
        if code:
            cfg = load_calibrated_table_config()
            stations = ((_library_cfg(library_id) or {}).get("stations") or {})
            if isinstance(stations, dict):
                for name, sheet in stations.items():
                    if site_code(str(name)) == code:
                        table = str(sheet).strip()
                        break
    if not table:
        return None

    devices = await _load_devices(executor, library_id=library_id, table=table)
    if mark_names:
        wanted_phys: list[tuple[str, str]] = []
        seen: set[str] = set()
        for mark in mark_names:
            phys = _match_device(devices, mark)
            if phys and phys not in seen:
                display = next((d for p, d in devices if p == phys), mark)
                wanted_phys.append((phys, display))
                seen.add(phys)
        devices = wanted_phys
    if not devices:
        return None

    cfg = load_calibrated_table_config()
    time_col = str(cfg.get("time_column") or "caijishijian").strip() or "caijishijian"
    qt = _quote_ident(table)
    qc = _quote_ident(time_col)
    expr = _time_expr("t", qc)
    present = _time_nonempty_clause("t", qc)
    selects = [f"{expr} AS data_time"]
    for physical, display in devices:
        selects.append(
            f"t.{_quote_ident(physical)} AS {_quote_ident(display)}"
        )
    sql = (
        f"SELECT {', '.join(selects)} FROM {qt} t "
        f"WHERE {present} "
        f"AND {expr} IS NOT NULL "
        f"AND {expr} >= :t_start AND {expr} < :t_end "
        f"ORDER BY data_time ASC NULLS LAST"
    )
    rows = await executor.execute(sql, {"t_start": t_start, "t_end": t_end})
    return table, devices, rows


def _endpoints_from_matrix(
    *,
    project_name: str,
    devices: list[tuple[str, str]],
    rows: list[dict[str, Any]],
    marks: list[str],
) -> list[dict[str, Any]]:
    """对每个标：窗内最早/最晚非空点 → settle_start/end。"""
    out: list[dict[str, Any]] = []
    for mark in marks:
        phys = _match_device(devices, mark)
        if not phys:
            continue
        display = next((d for p, d in devices if p == phys), mark)
        series: list[tuple[datetime, float]] = []
        for row in rows:
            ts = row.get("data_time")
            if not isinstance(ts, datetime):
                continue
            val = _f(row.get(display))
            if val is None:
                continue
            series.append((ts.replace(tzinfo=None), val))
        if len(series) < 2:
            continue
        series.sort(key=lambda x: x[0])
        t0, v0 = series[0]
        t1, v1 = series[-1]
        if t0 == t1:
            continue
        out.append(
            {
                "project_name": project_name,
                "station_name": mark,
                "settle_start": v0,
                "settle_end": v1,
                "time_start": t0,
                "time_end": t1,
            }
        )
    return out


async def _station_meta_map(
    executor: SQLExecutor,
    projects: list[str],
) -> dict[str, dict[str, Any]]:
    if not projects:
        return {}
    sql = (
        "SELECT name, area, lon, lat FROM t_station "
        "WHERE name = ANY(:names)"
    )
    try:
        rows = await executor.execute(sql, {"names": list(projects)})
    except Exception:  # noqa: BLE001
        logger.warning("calibrated t_station lookup failed", exc_info=True)
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        name = str(row.get("name") or "").strip()
        if name:
            out[name] = row
    return out


def _apply_area_and_meta(
    rows: list[dict[str, Any]],
    *,
    meta: dict[str, dict[str, Any]],
    area: str | None,
) -> list[dict[str, Any]]:
    area_filter = (area or "").strip() or None
    out: list[dict[str, Any]] = []
    for row in rows:
        project = str(row.get("project_name") or "").strip()
        st = meta.get(project) or {}
        area_val = str(st.get("area") or "").strip()
        if not area_val or area_val in _UNKNOWN_AREAS:
            info = lookup_site_display(project)
            if info and info.area:
                area_val = info.area
        if area_filter and area_val != area_filter:
            continue
        row = dict(row)
        row["area"] = area_val or None
        row["lon"] = st.get("lon")
        row["lat"] = st.get("lat")
        out.append(row)
    return out


async def calibrated_fcb_endpoints(
    *,
    resolved: dict[str, Any],
    executor: SQLExecutor,
    max_rows: int = 20000,
) -> list[dict[str, Any]]:
    """对齐 fcb_period_endpoints.sql 行形（不含 jyb）。"""
    t_start = _bind_ts(resolved.get("t_start"), key="t_start")
    t_end = _bind_ts(resolved.get("t_end"), key="t_end")
    area = resolved.get("area")
    marks_by_project: dict[str, list[str]] = defaultdict(list)
    for mark in load_layered_marks():
        if mark.table != "fcb":
            continue
        marks_by_project[mark.project_name].append(mark.station_name)

    sem = asyncio.Semaphore(_CONCURRENCY)
    results: list[dict[str, Any]] = []

    async def one(project: str, marks: list[str]) -> list[dict[str, Any]]:
        async with sem:
            got = await _fetch_station_matrix(
                executor,
                library_id="fcb",
                project_name=project,
                t_start=t_start,
                t_end=t_end,
                mark_names=marks,
            )
        if not got:
            return []
        _table, devices, rows = got
        return _endpoints_from_matrix(
            project_name=project, devices=devices, rows=rows, marks=marks
        )

    tasks = [one(p, ms) for p, ms in marks_by_project.items()]
    for chunk in await asyncio.gather(*tasks, return_exceptions=True):
        if isinstance(chunk, Exception):
            logger.warning("calibrated endpoint station failed: %s", chunk)
            continue
        results.extend(chunk)

    meta = await _station_meta_map(executor, list(marks_by_project.keys()))
    out = _apply_area_and_meta(results, meta=meta, area=str(area) if area else None)
    out.sort(key=lambda r: (str(r.get("area") or ""), str(r.get("project_name") or ""), str(r.get("station_name") or "")))
    if max_rows > 0:
        out = out[:max_rows]
    logger.info(
        "calibrated_fcb_endpoints rows=%s projects=%s source=%s",
        len(out),
        len(marks_by_project),
        DATA_SOURCE_CALIBRATED,
    )
    return out


async def calibrated_has_paired(
    *,
    resolved: dict[str, Any],
    executor: SQLExecutor,
) -> bool:
    """探测窗内是否有成对端点；全量结果写入 resolved 供后续 acquire 复用。"""
    cached = _load_endpoints_cache(resolved)
    if cached is not None:
        return bool(cached)
    # max_rows=0：不截断，把完整列表缓存给 q_fcb_endpoints
    rows = await calibrated_fcb_endpoints(resolved=resolved, executor=executor, max_rows=0)
    _store_endpoints_cache(resolved, rows)
    return bool(rows)


async def calibrated_max_data_time_before(
    *,
    before: datetime,
    resolved: dict[str, Any],
    executor: SQLExecutor,
) -> datetime | None:
    """各层位0清洗表在 before 之前的最大采集时间。"""
    keys = layer0_mark_keys()
    by_project: dict[str, list[str]] = defaultdict(list)
    for project, mark in keys:
        by_project[project].append(mark)
    if not by_project:
        return None
    cfg = load_calibrated_table_config()
    time_col = str(cfg.get("time_column") or "caijishijian").strip() or "caijishijian"
    qc = _quote_ident(time_col)
    sem = asyncio.Semaphore(_CONCURRENCY)
    maxima: list[datetime] = []

    async def one(project: str) -> datetime | None:
        table = lookup_calibrated_table("fcb", project)
        if not table:
            return None
        qt = _quote_ident(table)
        expr = _time_expr("t", qc)
        present = _time_nonempty_clause("t", qc)
        sql = (
            f"SELECT MAX({expr}) AS max_data_time FROM {qt} t "
            f"WHERE {present} AND {expr} IS NOT NULL AND {expr} < :before"
        )
        async with sem:
            rows = await executor.execute(sql, {"before": before.replace(tzinfo=None)})
        if not rows:
            return None
        raw = rows[0].get("max_data_time")
        if isinstance(raw, datetime):
            return raw.replace(tzinfo=None)
        return None

    for val in await asyncio.gather(
        *[one(p) for p in by_project.keys()], return_exceptions=True
    ):
        if isinstance(val, datetime):
            maxima.append(val)
    return max(maxima) if maxima else None


def _month_floor(ts: datetime) -> datetime:
    return datetime(ts.year, ts.month, 1)


async def calibrated_monthly_series_fcb(
    *,
    resolved: dict[str, Any],
    executor: SQLExecutor,
    max_rows: int = 20000,
) -> list[dict[str, Any]]:
    """对齐 forecast_series_fcb / typical_series_fcb：层位0月均。"""
    t_end = _bind_ts(resolved.get("t_end"), key="t_end")
    t_start = t_end - timedelta(days=365)
    area = resolved.get("area")
    keys = layer0_mark_keys()
    by_project: dict[str, list[str]] = defaultdict(list)
    for project, mark in keys:
        by_project[project].append(mark)

    sem = asyncio.Semaphore(_CONCURRENCY)
    out: list[dict[str, Any]] = []

    async def one(project: str, marks: list[str]) -> list[dict[str, Any]]:
        async with sem:
            got = await _fetch_station_matrix(
                executor,
                library_id="fcb",
                project_name=project,
                t_start=t_start,
                t_end=t_end,
                mark_names=marks,
            )
        if not got:
            return []
        _table, devices, rows = got
        buckets: dict[tuple[str, datetime], list[float]] = defaultdict(list)
        for mark in marks:
            phys = _match_device(devices, mark)
            if not phys:
                continue
            display = next((d for p, d in devices if p == phys), mark)
            for row in rows:
                ts = row.get("data_time")
                if not isinstance(ts, datetime):
                    continue
                val = _f(row.get(display))
                if val is None:
                    continue
                buckets[(mark, _month_floor(ts.replace(tzinfo=None)))].append(val)
        local: list[dict[str, Any]] = []
        for (mark, month), vals in buckets.items():
            if not vals:
                continue
            local.append(
                {
                    "project_name": project,
                    "station_name": mark,
                    "data_time": month,
                    "total_settle": sum(vals) / len(vals),
                }
            )
        return local

    for chunk in await asyncio.gather(
        *[one(p, ms) for p, ms in by_project.items()], return_exceptions=True
    ):
        if isinstance(chunk, Exception):
            logger.warning("calibrated monthly fcb failed: %s", chunk)
            continue
        out.extend(chunk)

    meta = await _station_meta_map(executor, list(by_project.keys()))
    if area:
        filtered: list[dict[str, Any]] = []
        area_filter = str(area).strip()
        for row in out:
            project = str(row.get("project_name") or "")
            st = meta.get(project) or {}
            area_val = str(st.get("area") or "").strip()
            if not area_val:
                info = lookup_site_display(project)
                area_val = (info.area if info else "") or ""
            if area_val == area_filter:
                filtered.append(row)
        out = filtered
    out.sort(
        key=lambda r: (
            str(r.get("project_name") or ""),
            str(r.get("station_name") or ""),
            r.get("data_time") or datetime.min,
        )
    )
    if max_rows > 0:
        out = out[:max_rows]
    return out


async def calibrated_monthly_series_aux(
    *,
    library_id: str,
    resolved: dict[str, Any],
    executor: SQLExecutor,
    projects: list[str],
    value_field: str,
    max_rows: int = 20000,
) -> list[dict[str, Any]]:
    """地下水 elevation / 孔隙水压力：取站内第一设备列做月均。"""
    t_end = _bind_ts(resolved.get("t_end"), key="t_end")
    t_start = t_end - timedelta(days=365)
    area = resolved.get("area")
    # 规范化到 yaml 键
    canon_projects: list[str] = []
    for name in projects:
        hit = canonical_project(name, library_id) or str(name).strip()
        if hit and hit not in canon_projects:
            canon_projects.append(hit)

    sem = asyncio.Semaphore(_CONCURRENCY)
    out: list[dict[str, Any]] = []

    async def one(project: str) -> list[dict[str, Any]]:
        async with sem:
            got = await _fetch_station_matrix(
                executor,
                library_id=library_id,
                project_name=project,
                t_start=t_start,
                t_end=t_end,
                mark_names=None,
            )
        if not got:
            return []
        _table, devices, rows = got
        if not devices:
            return []
        # 取字典序第一个设备列（近似 realtime MAX(station_name)）
        physical, display = sorted(devices, key=lambda x: x[1])[0]
        buckets: dict[datetime, list[float]] = defaultdict(list)
        for row in rows:
            ts = row.get("data_time")
            if not isinstance(ts, datetime):
                continue
            val = _f(row.get(display))
            if val is None:
                continue
            buckets[_month_floor(ts.replace(tzinfo=None))].append(val)
        local: list[dict[str, Any]] = []
        for month, vals in buckets.items():
            item = {
                "project_name": project,
                "station_name": display,
                "data_time": month,
                value_field: sum(vals) / len(vals),
            }
            if value_field == "elevation":
                item["deep"] = None
            local.append(item)
        return local

    for chunk in await asyncio.gather(
        *[one(p) for p in canon_projects], return_exceptions=True
    ):
        if isinstance(chunk, Exception):
            logger.warning("calibrated monthly %s failed: %s", library_id, chunk)
            continue
        out.extend(chunk)

    if area:
        meta = await _station_meta_map(executor, canon_projects)
        area_filter = str(area).strip()
        filtered = []
        for row in out:
            project = str(row.get("project_name") or "")
            st = meta.get(project) or {}
            area_val = str(st.get("area") or "").strip()
            if not area_val:
                info = lookup_site_display(project)
                area_val = (info.area if info else "") or ""
            if area_val == area_filter:
                filtered.append(row)
        out = filtered
    out.sort(
        key=lambda r: (str(r.get("project_name") or ""), r.get("data_time") or datetime.min)
    )
    if max_rows > 0:
        out = out[:max_rows]
    return out


async def run_calibrated_sql_template(
    *,
    sql_file: str,
    resolved: dict[str, Any],
    executor: SQLExecutor,
    max_rows: int = 20000,
) -> tuple[list[dict[str, Any]], str]:
    """编排侧入口：按 sql_file 分流到清洗适配器。"""
    name = (sql_file or "").strip().lower()
    tag = f"calibrated:{name}"
    if name in CALIBRATED_EMPTY_SQL_FILES:
        logger.info("calibrated sql empty (no wash tables) file=%s", name)
        return [], tag
    if name in {"fcb_period_endpoints.sql", "period_probe_paired.sql"}:
        cached = _load_endpoints_cache(resolved)
        if cached is not None:
            rows = list(cached)
            tag = f"{tag}+cache"
            logger.info(
                "calibrated_fcb_endpoints cache hit rows=%s file=%s",
                len(rows),
                name,
            )
        else:
            rows = await calibrated_fcb_endpoints(
                resolved=resolved, executor=executor, max_rows=0
            )
            _store_endpoints_cache(resolved, rows)
        if max_rows > 0:
            rows = rows[:max_rows]
        if name == "period_probe_paired.sql":
            rows = rows[:1]
        return rows, tag
    if name == "period_probe_max_time.sql":
        before = _bind_ts(resolved.get("t_end"), key="t_end")
        mx = await calibrated_max_data_time_before(
            before=before, resolved=resolved, executor=executor
        )
        if mx is None:
            return [], tag
        return [{"max_data_time": mx}], tag
    if name in {"forecast_series_fcb.sql", "typical_series_fcb.sql"}:
        rows = await calibrated_monthly_series_fcb(
            resolved=resolved, executor=executor, max_rows=max_rows
        )
        return rows, tag
    if name in {"forecast_series_dxswj.sql", "typical_series_dxswj.sql"}:
        params = resolved_sql_params(resolved, sql_file=name)
        projects = list(params.get("dxswj_projects") or project_names("dxswj"))
        rows = await calibrated_monthly_series_aux(
            library_id="dxswj",
            resolved=resolved,
            executor=executor,
            projects=projects,
            value_field="elevation",
            max_rows=max_rows,
        )
        return rows, tag
    if name in {"forecast_series_kxsylj.sql", "typical_series_kxsylj.sql"}:
        params = resolved_sql_params(resolved, sql_file=name)
        projects = list(params.get("kxsylj_projects") or project_names("kxsylj"))
        # 孔压字段名在 realtime 为 pressure / 视 SQL；预测用 aux
        # typical/forecast kxsylj SQL 列名需核对
        rows = await calibrated_monthly_series_aux(
            library_id="kxsylj",
            resolved=resolved,
            executor=executor,
            projects=projects,
            value_field="pressure",
            max_rows=max_rows,
        )
        # 兼容读 total / value 的下游：同时带 aux 常见别名
        for row in rows:
            if "pressure" in row and "pore_pressure" not in row:
                row["pore_pressure"] = row["pressure"]
        return rows, tag
    raise ValueError(f"calibrated_sql_unsupported:{sql_file}")
