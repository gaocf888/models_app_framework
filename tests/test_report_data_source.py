"""报告 data_source：默认值、解析、清洗 endpoints 适配。"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.analysis_agent.data_source import (
    default_report_data_source,
    parse_report_data_source,
    resolve_report_data_source,
)
from app.analysis_agent.deterministics.calibrated_wash import (
    _endpoints_from_matrix,
    _match_device,
    run_calibrated_sql_template,
)
from app.models.analysis_agent import AnalysisAgentOptions


def test_parse_and_defaults() -> None:
    assert parse_report_data_source(None) is None
    assert parse_report_data_source("") is None
    assert parse_report_data_source("realtime") == "realtime"
    assert parse_report_data_source("calibrated") == "calibrated"
    assert parse_report_data_source("manual") == "calibrated"
    assert default_report_data_source("subsidence_daily") == "realtime"
    assert default_report_data_source("subsidence_weekly") == "realtime"
    assert default_report_data_source("subsidence_monthly") == "realtime"
    assert default_report_data_source("subsidence_quarterly") == "calibrated"
    assert default_report_data_source("subsidence_yearly") == "calibrated"
    assert resolve_report_data_source("subsidence_quarterly", {}) == "calibrated"
    assert (
        resolve_report_data_source("subsidence_quarterly", {"data_source": "realtime"})
        == "realtime"
    )
    assert resolve_report_data_source("subsidence_daily", {}) == "realtime"
    assert (
        resolve_report_data_source("subsidence_daily", {"data_source": "calibrated"})
        == "calibrated"
    )


def test_options_model_accepts_data_source() -> None:
    opts = AnalysisAgentOptions(data_source="calibrated")
    assert opts.data_source == "calibrated"
    opts2 = AnalysisAgentOptions()
    assert opts2.data_source is None
    with pytest.raises(ValueError):
        AnalysisAgentOptions(data_source="bogus")


def test_match_device_and_endpoints_from_matrix() -> None:
    devices = [("f10_7", "F10-7"), ("f10_0", "F10-0")]
    assert _match_device(devices, "F10-7") == "f10_7"
    rows = [
        {"data_time": datetime(2026, 7, 1, 0, 0, 0), "F10-7": -1.0, "F10-0": 0.5},
        {"data_time": datetime(2026, 9, 1, 0, 0, 0), "F10-7": -3.0, "F10-0": 1.5},
    ]
    out = _endpoints_from_matrix(
        project_name="F10(洼里)",
        devices=devices,
        rows=rows,
        marks=["F10-7", "F10-0"],
    )
    assert len(out) == 2
    by_mark = {r["station_name"]: r for r in out}
    assert by_mark["F10-7"]["settle_start"] == -1.0
    assert by_mark["F10-7"]["settle_end"] == -3.0


@pytest.mark.asyncio
async def test_calibrated_qxz_returns_empty() -> None:
    executor = MagicMock()
    executor.execute = AsyncMock(return_value=[])
    rows, tag = await run_calibrated_sql_template(
        sql_file="forecast_series_qxz.sql",
        resolved={"t_end": "2026-10-01T00:00:00", "t_start": "2026-07-01T00:00:00"},
        executor=executor,
    )
    assert rows == []
    assert tag.startswith("calibrated:")
    executor.execute.assert_not_called()


@pytest.mark.asyncio
async def test_calibrated_endpoints_skips_missing_table(monkeypatch) -> None:
    from app.analysis_agent.deterministics import calibrated_wash as mod

    monkeypatch.setattr(mod, "load_layered_marks", lambda: ())
    executor = MagicMock()
    executor.execute = AsyncMock(return_value=[])
    rows, _tag = await run_calibrated_sql_template(
        sql_file="fcb_period_endpoints.sql",
        resolved={"t_start": "2026-07-01T00:00:00", "t_end": "2026-10-01T00:00:00"},
        executor=executor,
    )
    assert rows == []


@pytest.mark.asyncio
async def test_calibrated_endpoints_builds_delta_rows(monkeypatch) -> None:
    from app.analysis_agent.deterministics import calibrated_wash as mod
    from app.analysis_agent.deterministics.coverage import LayeredMark

    monkeypatch.setattr(
        mod,
        "load_layered_marks",
        lambda: (
            LayeredMark(
                project_name="F10(洼里)",
                station_name="F10-7",
                monitor_layer=0,
                table="fcb",
            ),
        ),
    )
    monkeypatch.setattr(mod, "lookup_calibrated_table", lambda _lib, _proj: "sheet_zpttuf")
    monkeypatch.setattr(
        mod,
        "_load_devices",
        AsyncMock(return_value=[("f10_7", "F10-7")]),
    )

    async def _exec(sql: str, params=None):
        if "information_schema" in sql:
            return [{"column_name": "caijishijian"}, {"column_name": "f10_7"}]
        if "FROM t_station" in sql:
            return [{"name": "F10(洼里)", "area": "大兴区", "lon": 116.5, "lat": 39.7}]
        return [
            {"data_time": datetime(2026, 7, 1, 0, 0, 0), "F10-7": -1.2},
            {"data_time": datetime(2026, 9, 15, 12, 0, 0), "F10-7": -4.5},
        ]

    executor = MagicMock()
    executor.execute = AsyncMock(side_effect=_exec)
    rows, tag = await run_calibrated_sql_template(
        sql_file="fcb_period_endpoints.sql",
        resolved={"t_start": "2026-07-01T00:00:00", "t_end": "2026-10-01T00:00:00"},
        executor=executor,
    )
    assert tag.startswith("calibrated:")
    assert len(rows) == 1
    assert rows[0]["project_name"] == "F10(洼里)"
    assert rows[0]["station_name"] == "F10-7"
    assert rows[0]["settle_start"] == -1.2
    assert rows[0]["settle_end"] == -4.5
    assert rows[0]["area"] == "大兴区"
    # 窗内查询须排除空串时间，避免 CAST('' AS timestamp)
    matrix_calls = [
        c.args[0]
        for c in executor.execute.await_args_list
        if isinstance(c.args[0], str) and "FROM \"sheet_zpttuf\"" in c.args[0]
    ]
    assert matrix_calls
    assert "btrim(" in matrix_calls[0].lower()
    assert "<> ''" in matrix_calls[0]


@pytest.mark.asyncio
async def test_calibrated_endpoints_cache_reuse_between_probe_and_acquire(
    monkeypatch,
) -> None:
    from app.analysis_agent.deterministics import calibrated_wash as mod
    from app.analysis_agent.deterministics.coverage import LayeredMark

    monkeypatch.setattr(
        mod,
        "load_layered_marks",
        lambda: (
            LayeredMark(
                project_name="F10(洼里)",
                station_name="F10-7",
                monitor_layer=0,
                table="fcb",
            ),
        ),
    )
    monkeypatch.setattr(mod, "lookup_calibrated_table", lambda _lib, _proj: "sheet_zpttuf")
    monkeypatch.setattr(
        mod,
        "_load_devices",
        AsyncMock(return_value=[("f10_7", "F10-7")]),
    )

    async def _exec(sql: str, params=None):
        if "FROM t_station" in sql:
            return [{"name": "F10(洼里)", "area": "大兴区", "lon": 116.5, "lat": 39.7}]
        return [
            {"data_time": datetime(2026, 7, 1, 0, 0, 0), "F10-7": -1.2},
            {"data_time": datetime(2026, 9, 15, 12, 0, 0), "F10-7": -4.5},
        ]

    executor = MagicMock()
    executor.execute = AsyncMock(side_effect=_exec)
    resolved = {"t_start": "2026-07-01T00:00:00", "t_end": "2026-10-01T00:00:00"}

    assert await mod.calibrated_has_paired(resolved=resolved, executor=executor) is True
    calls_after_probe = executor.execute.await_count

    rows, tag = await run_calibrated_sql_template(
        sql_file="fcb_period_endpoints.sql",
        resolved=resolved,
        executor=executor,
    )
    assert "+cache" in tag
    assert len(rows) == 1
    assert rows[0]["station_name"] == "F10-7"
    # acquire 命中缓存，不再扫表
    assert executor.execute.await_count == calls_after_probe


def test_period_sse_includes_data_source() -> None:
    from app.analysis_agent.period import period_sse_dict

    out = period_sse_dict(
        {
            "t_start": "a",
            "t_end": "b",
            "period_label": "2026年第三季度",
            "data_source": "calibrated",
            "data_source_label": "人工清洗数据",
        }
    )
    assert out["data_source"] == "calibrated"
    assert out["data_source_label"] == "人工清洗数据"
