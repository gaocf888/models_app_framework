"""意图时间窗强制覆盖表达式 RHS。"""

from __future__ import annotations

from app.nl2sql.chain import NL2SQLChain


def test_force_align_replaces_extract_day_hack() -> None:
    chain = NL2SQLChain.__new__(NL2SQLChain)
    sql = (
        "SELECT * FROM t_data_wash_kxsylj k WHERE "
        "k.data_time >= (CURRENT_DATE - INTERVAL '1 day' * (EXTRACT(DAY FROM CURRENT_DATE) - 28)) "
        "AND k.data_time < (CURRENT_DATE - INTERVAL '1 day' * (EXTRACT(DAY FROM CURRENT_DATE) - 28) + INTERVAL '1 day')"
    )
    start = "make_date(EXTRACT(YEAR FROM CURRENT_DATE)::int, 11, 28)"
    end = f"({start} + INTERVAL '1 day')"
    out, notes = chain._rewrite_dynamic_time_window(
        sql, start_expr=start, end_expr=end, tag="day_cur_11_28"
    )
    assert any("force" in n or "dynamic_time_window" in n for n in notes)
    assert "EXTRACT(DAY FROM CURRENT_DATE) - 28" not in out
    assert start in out
    assert "k.data_time >=" in out
    assert "k.data_time <" in out
