"""日历日快照确定性 SQL。"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.data_query_agent.acquire import _query_one, is_calendar_day_time
from app.data_query_agent.catalog import get_library_catalog
from app.data_query_agent.day_snapshot_sql import build_day_snapshot_list_sql
from app.data_query_agent.scope_intent import resolve_scope_intent
from app.models.nl2sql import NL2SQLQueryResponse


def test_day_snapshot_sql_kxsylj_distinct_on() -> None:
    lib = get_library_catalog().get("kxsylj")
    assert lib is not None
    scope = resolve_scope_intent(
        "请帮我查询当前站点11月28日最新的监测数据",
        lib,
        station_id="F40(大丰营)",
        district="延庆区",
    )
    assert is_calendar_day_time(scope)
    sql, params = build_day_snapshot_list_sql(lib, scope, max_rows=50)
    low = sql.lower()
    assert "distinct on (f.station_name)" in low
    assert "t_data_wash_kxsylj" in low
    assert "order by f.station_name, f.data_time desc" in low
    assert low.count("order by") >= 2  # 内层 DISTINCT + 外层 ABS
    assert "any(:projects)" in low or "f.project_name" in low
    assert isinstance(params["t_start"], datetime)
    assert params["t_start"].month == 11 and params["t_start"].day == 28


@pytest.mark.asyncio
async def test_day_snapshot_failure_falls_back_to_llm() -> None:
    lib = get_library_catalog().get("kxsylj")
    assert lib is not None
    scope = resolve_scope_intent(
        "请帮我查询F40(大丰营)11月28日最新的监测数据",
        lib,
        station_id="F40(大丰营)",
    )
    nl2sql = MagicMock()
    nl2sql.query = AsyncMock(
        return_value=NL2SQLQueryResponse(
            sql="SELECT 1 FROM t_data_wash_kxsylj",
            rows=[{"station_name": "K40-1", "pressure": 1.0}],
        )
    )
    with patch(
        "app.data_query_agent.day_snapshot_sql.fetch_day_snapshot_list",
        new=AsyncMock(side_effect=RuntimeError("day_boom")),
    ):
        item = await _query_one(
            nl2sql=nl2sql,
            user_id="u1",
            session_id="s1",
            request_id="r1",
            query="请帮我查询F40(大丰营)11月28日最新的监测数据",
            library=lib,
            scope=scope,
            plan_item_id="q_list",
            grain="station",
            max_rows=50,
        )
    assert item.ok is True
    assert nl2sql.query.await_count == 1
