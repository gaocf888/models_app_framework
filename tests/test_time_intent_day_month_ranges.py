"""日起止 / 月起止 / 常用相对窗解析回归。"""

from __future__ import annotations

from datetime import datetime

from app.nl2sql.time_intent_display import (
    extract_time_window_from_question,
    resolve_statistical_time_range_display,
)


def test_exact_day_cn_and_iso() -> None:
    w = extract_time_window_from_question("查询2026年11月28日监测数据")
    assert w is not None
    assert w[2] == "day_2026_11_28"
    assert "2026-11-28" in w[0]
    w2 = extract_time_window_from_question("查询2026-11-28监测数据")
    assert w2 is not None
    assert w2[2] == "day_2026_11_28"


def test_day_range_cn_and_iso() -> None:
    w = extract_time_window_from_question(
        "查询2026年11月1日到2026年11月5日的沉降"
    )
    assert w is not None
    assert w[2] == "day_range_2026_11_01_2026_11_05"
    assert w[0] == "'2026-11-01 00:00:00'"
    assert w[1] == "'2026-11-06 00:00:00'"
    disp = resolve_statistical_time_range_display(
        "2026年11月1日到2026年11月5日",
        now=datetime(2026, 12, 8),
    )
    assert disp[0].startswith("2026-11-01")
    assert disp[1].startswith("2026-11-05")

    w2 = extract_time_window_from_question("2026-11-01~2026-11-05孔压")
    assert w2 is not None
    assert w2[2] == "day_range_2026_11_01_2026_11_05"

    w3 = extract_time_window_from_question(
        "请帮我查询当前站点2026/10/05到2026/10/15的沉降量"
    )
    assert w3 is not None
    assert w3[2] == "day_range_2026_10_05_2026_10_15"
    assert w3[0] == "'2026-10-05 00:00:00'"
    assert w3[1] == "'2026-10-16 00:00:00'"
    w4 = extract_time_window_from_question("查询2026/10/05监测数据")
    assert w4 is not None
    assert w4[2] == "day_2026_10_05"


def test_month_and_quarter_relative() -> None:
    assert extract_time_window_from_question("本月沉降")[2] == "this_month"
    assert extract_time_window_from_question("上月沉降")[2] == "last_month"
    assert extract_time_window_from_question("本季度沉降")[2] == "this_quarter"
    assert extract_time_window_from_question("上季度沉降")[2] == "last_quarter"
    assert extract_time_window_from_question("第三季度沉降")[2] == "quarter_cur_3"


def test_month_range() -> None:
    w = extract_time_window_from_question("2026年11月至2026年12月监测")
    assert w is not None
    assert w[2] == "month_range_2026_11_2026_12"
    assert w[0] == "'2026-11-01 00:00:00'"
    assert w[1] == "'2027-01-01 00:00:00'"

    w2 = extract_time_window_from_question("11月份到12月份沉降")
    assert w2 is not None
    assert w2[2] == "month_range_cur_11_12"


def test_day_cur_nov28() -> None:
    w = extract_time_window_from_question("请帮我查询当前站点11月28日最新的监测数据")
    assert w is not None
    assert w[2] == "day_cur_11_28"
