"""HUD 时序确定性 SQL：区间窗内原始点 / 区日均，禁止层位0过滤。"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.data_query_agent.acquire import _query_one
from app.data_query_agent.catalog import get_library_catalog
from app.data_query_agent.hud_series_sql import build_hud_series_sql
from app.data_query_agent.scope_intent import resolve_scope_intent
from app.models.nl2sql import NL2SQLQueryResponse
from app.nl2sql.sql_dialect import adapt_mysql_time_expr_to_postgres
from app.nl2sql.suggested_filters_rewrite import sanitize_hud_series_suggested_filters


def test_hud_series_sql_fcb_station_all_devices_no_rep_marks() -> None:
    lib = get_library_catalog().get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("请帮我查询F35(张家务)上周的地面沉降量", lib)
    assert scope.grain == "station"
    assert scope.confirmed_scope.get("station_id") == "F35(张家务)" or scope.confirmed_scope.get(
        "station_name"
    ) == "F35(张家务)"
    sql, params = build_hud_series_sql(lib, scope, grain="station", max_rows=50)
    low = sql.lower()
    assert "t_data_wash_fcb" in low
    assert "f.total_settle" in low
    assert "f.data_time" in low
    assert "any(:rep_marks)" not in low
    assert "rep_marks" not in params
    assert "any(:projects)" in low
    assert any("F35(张家务)" in str(p) for p in params["projects"])
    assert "order by f.station_name, f.data_time" in low
    assert "row_number()" not in low
    assert isinstance(params["t_start"], datetime)
    assert isinstance(params["t_end"], datetime)
    assert int(params["limit"]) >= 500


def test_hud_series_sql_dxswj_elevation_only_query() -> None:
    lib = get_library_catalog().get("dxswj")
    assert lib is not None
    query = "请帮我查询当前站点上周的水位标高的变化量"
    scope = resolve_scope_intent(query, lib)
    sql, _params = build_hud_series_sql(
        lib, scope, grain="station", max_rows=50, query=query
    )
    low = sql.lower()
    assert "t_data_wash_dxswj" in low
    assert "f.elevation" in low
    assert "f.deep" not in low


def test_hud_series_sql_district_day_avg() -> None:
    lib = get_library_catalog().get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("朝阳区上周分层标平均沉降时序", lib)
    # grain 可能因问句略有差异；强制用 district 模板断言 SQL 形态
    scope.grain = "district"  # type: ignore[misc]
    if not (scope.confirmed_scope or {}).get("district"):
        scope.confirmed_scope = {**(scope.confirmed_scope or {}), "district": "朝阳区"}
    sql, params = build_hud_series_sql(lib, scope, grain="district", max_rows=50)
    low = sql.lower()
    assert "date_trunc('day'" in low
    assert "avg(f.total_settle)" in low
    assert "group by s.area" in low
    assert params.get("area") == "朝阳区"


@pytest.mark.asyncio
async def test_hud_series_failure_falls_back_to_llm() -> None:
    lib = get_library_catalog().get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("请帮我查询F2(望京)上周的沉降量", lib)
    nl2sql = MagicMock()
    nl2sql.query = AsyncMock(
        return_value=NL2SQLQueryResponse(
            sql="SELECT station_name, data_time, total_settle FROM t_data_wash_fcb",
            rows=[{"station_name": "F2-7", "data_time": "2026-01-01", "total_settle": 1.0}],
        )
    )
    with patch(
        "app.data_query_agent.hud_series_sql.fetch_hud_series",
        new=AsyncMock(side_effect=RuntimeError("hud_boom")),
    ):
        item = await _query_one(
            nl2sql=nl2sql,
            user_id="u1",
            session_id="s1",
            request_id="r1",
            query="请帮我查询F2(望京)上周的沉降量",
            library=lib,
            scope=scope,
            plan_item_id="q_hud_series",
            grain="station",
            max_rows=50,
        )
    assert item.ok is True
    assert nl2sql.query.await_count == 1
    call_kw = nl2sql.query.await_args
    req = call_kw.args[0] if call_kw.args else call_kw.kwargs.get("req")
    # acquire 把 hint 写在 NL2SQLQueryRequest.sql_gen_extra_hint
    hint = getattr(req, "sql_gen_extra_hint", "") or ""
    assert "HUD硬约束" in hint
    assert "禁止 DATE_SUB" in hint


def test_date_sub_nested_date_trunc_rewrites_to_postgres() -> None:
    raw = "DATE_SUB((date_trunc('week', CURRENT_DATE)::date), INTERVAL 7 DAY)"
    out = adapt_mysql_time_expr_to_postgres(raw)
    assert "DATE_SUB" not in out.upper()
    assert "interval '7 day'" in out.lower() or "interval '7 days'" in out.lower()
    assert "date_trunc('week'" in out.lower()


def test_sanitize_hud_filters_drops_layer0_and_clamps_station() -> None:
    filters = [
        {
            "table": "t_data_wash_fcb",
            "column": "project_name",
            "op": "in",
            "value": ["F35(张家务)", "F8(周村)"],
            "source": "device_station_map",
        },
        {
            "table": "t_data_wash_fcb",
            "column": "station_name",
            "op": "in",
            "value": ["F8-1", "F8-10"],
            "source": "fcb_layer0",
        },
    ]
    out = sanitize_hud_series_suggested_filters(
        filters, confirmed_scope={"station_name": "F35(张家务)"}
    )
    assert all(str(x.get("source")) != "fcb_layer0" for x in out if isinstance(x, dict))
    proj = next(x for x in out if isinstance(x, dict) and x.get("column") == "project_name")
    assert proj.get("op") == "="
    assert proj.get("value") == "F35(张家务)"
