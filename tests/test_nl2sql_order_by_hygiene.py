"""双 ORDER BY / DISTINCT ON 合并。"""

from __future__ import annotations

from app.nl2sql.order_by_hygiene import (
    count_top_level_order_by,
    merge_duplicate_order_by,
    validate_single_top_level_order_by,
)


def test_merge_distinct_on_double_order_by() -> None:
    sql = (
        "SELECT DISTINCT ON (t_data_wash_kxsylj.station_name) "
        "t_data_wash_kxsylj.station_name, t_data_wash_kxsylj.pressure, "
        "t_data_wash_kxsylj.data_time FROM t_data_wash_kxsylj "
        "WHERE t_data_wash_kxsylj.project_name = 'F40(大丰营)' "
        "ORDER BY t_data_wash_kxsylj.station_name, t_data_wash_kxsylj.data_time DESC "
        "ORDER BY ABS(t_data_wash_kxsylj.pressure) DESC, t_data_wash_kxsylj.station_name "
        "LIMIT 500"
    )
    assert count_top_level_order_by(sql) >= 2
    ok, reason = validate_single_top_level_order_by(sql)
    assert not ok
    assert reason and "ORDER BY" in reason

    merged, notes = merge_duplicate_order_by(sql)
    assert count_top_level_order_by(merged) == 1
    assert "order_by_merge" in ",".join(notes)
    assert "DISTINCT ON" in merged.upper()
    low = merged.lower()
    # 内层 DISTINCT 排序 + 外层 ABS 或合并后仅一段
    assert "order by" in low
    assert low.count("order by order by") == 0


def test_merge_without_distinct_keeps_first() -> None:
    sql = (
        "SELECT a, b FROM t ORDER BY a DESC ORDER BY b ASC LIMIT 10"
    )
    merged, notes = merge_duplicate_order_by(sql)
    assert "order_by_merge_drop_extra" in notes
    assert count_top_level_order_by(merged) == 1
    assert "ORDER BY a DESC" in merged
    assert "ORDER BY b ASC" not in merged
