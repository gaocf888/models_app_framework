"""展示时间：墙钟空格分隔，无 ISO T。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from app.data_query_agent.assemble import _cell as assemble_cell
from app.data_query_agent.browse import _cell as browse_cell
from app.data_query_agent.display_time import format_display_temporal


def test_format_display_temporal_datetime_and_iso_string() -> None:
    assert format_display_temporal(datetime(2026, 12, 4, 23, 0, 0)) == "2026-12-04 23:00:00"
    assert format_display_temporal("2026-12-04T23:00:00") == "2026-12-04 23:00:00"
    assert format_display_temporal("2026-12-04T23:00:00+08:00") == "2026-12-04 23:00:00"
    assert format_display_temporal(date(2026, 12, 4)) == "2026-12-04"
    tz = datetime(2026, 12, 4, 23, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    assert format_display_temporal(tz) == "2026-12-04 23:00:00"


def test_assemble_and_browse_cell_strip_iso_t() -> None:
    assert assemble_cell(datetime(2026, 12, 4, 23, 0, 0)) == "2026-12-04 23:00:00"
    assert assemble_cell("2026-12-04T23:00:00") == "2026-12-04 23:00:00"
    assert browse_cell(datetime(2026, 12, 4, 23, 0, 0)) == "2026-12-04 23:00:00"
    assert browse_cell("2026-12-04T23:00:00") == "2026-12-04 23:00:00"
