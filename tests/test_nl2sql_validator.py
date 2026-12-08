import re

from app.nl2sql.entity_rules import EntityRule, check_entity_rules
from app.nl2sql.validator import SQLValidator


def test_validate_sql_in_markdown_code_fence() -> None:
    validator = SQLValidator()
    sql = """```sql
SELECT temperature, date_time
FROM base_temp_device
WHERE temp_type = '高温过热器'
ORDER BY temperature DESC;
```"""
    assert validator.validate(sql)
    assert validator.normalize_sql(sql).startswith("SELECT")


def test_validate_cte_select_sql() -> None:
    validator = SQLValidator()
    sql = "WITH t AS (SELECT 1 AS a) SELECT a FROM t;"
    assert validator.validate(sql)


def test_extract_cte_names_multi() -> None:
    v = SQLValidator()
    sql = (
        "WITH ranked AS (SELECT 1 AS a FROM t_data_wash_fcb), "
        "period AS (SELECT a FROM ranked) "
        "SELECT a FROM period"
    )
    assert v.extract_cte_names(sql) == {"ranked", "period"}


def test_validate_identifiers_skips_cte_aliases() -> None:
    """CTE 名不当物理表做白名单；体内真实基表仍校验。"""
    v = SQLValidator()
    sql = (
        "WITH ranked AS ("
        " SELECT f.project_name, f.station_name, s.area, f.total_settle, f.data_time,"
        " ROW_NUMBER() OVER (PARTITION BY f.project_name, f.station_name ORDER BY f.data_time ASC) AS rn_asc,"
        " ROW_NUMBER() OVER (PARTITION BY f.project_name, f.station_name ORDER BY f.data_time DESC) AS rn_desc"
        " FROM t_data_wash_fcb f JOIN t_station s ON f.project_name = s.name"
        " WHERE f.data_time >= (NOW() - INTERVAL '7 days') AND f.data_time < NOW()"
        "), period AS ("
        " SELECT project_name, station_name, area,"
        " MAX(CASE WHEN rn_asc = 1 THEN total_settle END)"
        "  - MAX(CASE WHEN rn_desc = 1 THEN total_settle END) AS period_settle_mm"
        " FROM ranked"
        " GROUP BY project_name, station_name, area"
        ") SELECT area, COUNT(DISTINCT project_name) AS station_cnt,"
        " AVG(period_settle_mm) AS avg_period_settle_mm"
        " FROM period GROUP BY area ORDER BY avg_period_settle_mm ASC"
    )
    ok, reason = v.validate_identifiers(
        sql,
        allowed_tables={"t_data_wash_fcb", "t_station"},
        allowed_columns=None,
    )
    assert ok, reason

    # 体内未知物理表仍应拒绝
    bad = "WITH ranked AS (SELECT 1 FROM secret_table) SELECT * FROM ranked"
    ok2, reason2 = v.validate_identifiers(
        bad,
        allowed_tables={"t_data_wash_fcb", "t_station"},
        allowed_columns=None,
    )
    assert not ok2
    assert reason2 is not None
    assert "secret_table" in reason2
    assert "ranked" not in reason2


def test_normalize_sql_collapses_whitespace_outside_strings() -> None:
    v = SQLValidator()
    raw = """SELECT *
FROM monitor_hotarea_temp
WHERE boiler_id = '1'
ORDER BY highest_temp DESC;"""
    norm = v.normalize_sql(raw)
    assert "\n" not in norm
    assert norm.startswith("SELECT * FROM monitor_hotarea_temp WHERE")
    assert "ORDER BY highest_temp DESC" in norm


def test_normalize_sql_preserves_newline_inside_string_literal() -> None:
    v = SQLValidator()
    raw = "SELECT 1 FROM t WHERE x = 'a\nb'"
    norm = v.normalize_sql(raw)
    assert "SELECT 1 FROM t WHERE x = " in norm
    assert "'a\nb'" in norm


def test_normalize_sql_preserves_doubled_single_quote_in_string() -> None:
    v = SQLValidator()
    raw = "SELECT 1\nFROM t\nWHERE x = 'it''s ok'"
    norm = v.normalize_sql(raw)
    assert "it''s ok" in norm
    assert "\n" not in norm


def test_validate_identifiers_accepts_qualified_allowed_columns() -> None:
    """白名单可为 table.column；与 SQL 裸列名比对时仍应通过。"""
    v = SQLValidator()
    sql = (
        "SELECT f.station_id, f.total_settle, s.area "
        "FROM t_data_wash_fcb AS f "
        "JOIN t_station AS s ON f.project_name = s.name"
    )
    ok, reason = v.validate_identifiers(
        sql,
        allowed_tables={"t_data_wash_fcb", "t_station"},
        allowed_columns={
            "t_data_wash_fcb.station_id",
            "t_data_wash_fcb.total_settle",
            "t_data_wash_fcb.project_name",
            "t_station.area",
            "t_station.name",
        },
    )
    assert ok, reason
    assert reason is None


def test_validate_identifiers_reject_unknown_table() -> None:
    validator = SQLValidator()
    sql = "SELECT * FROM temperature_record t JOIN account_boiler b ON t.boiler_id = b.boiler_id"
    ok, reason = validator.validate_identifiers(
        sql,
        allowed_tables={"base_temp_device", "account_boiler"},
        allowed_columns={"boiler_id"},
    )
    assert not ok
    assert reason is not None
    assert "unknown tables" in reason


def test_validate_identifiers_reject_unknown_column_on_physical_alias() -> None:
    v = SQLValidator()
    sql = "SELECT t.fake_col FROM monitor_hotarea_temp t"
    ok, reason = v.validate_identifiers(
        sql,
        allowed_tables={"monitor_hotarea_temp"},
        allowed_columns={"id", "start_time"},
    )
    assert not ok
    assert reason is not None
    assert "unknown columns" in reason
    assert "fake_col" in reason


def test_validate_identifiers_ignores_subquery_derived_column_alias() -> None:
    """子查询别名上的派生列（如 max_start_time）不参与 flat 列白名单。"""
    v = SQLValidator()
    sql = (
        "SELECT ab.boiler_name, t.start_time, latest.max_start_time "
        "FROM account_boiler ab "
        "INNER JOIN monitor_hotarea_temp t ON t.boiler_id = ab.boiler_id "
        "INNER JOIN ("
        " SELECT boiler_id, MAX(start_time) AS max_start_time "
        " FROM monitor_hotarea_temp GROUP BY boiler_id"
        ") latest ON latest.boiler_id = t.boiler_id "
        "WHERE t.start_time = latest.max_start_time"
    )
    ok, reason = v.validate_identifiers(
        sql,
        allowed_tables={"account_boiler", "monitor_hotarea_temp"},
        allowed_columns={
            "boiler_id",
            "boiler_name",
            "start_time",
            "mw_value",
        },
    )
    assert ok, reason


def test_parse_table_aliases_simple_join() -> None:
    v = SQLValidator()
    sql = "SELECT a.id FROM orders a JOIN orders b ON a.id = b.user_id"
    m = v.parse_table_aliases_from_sql(sql)
    assert m.get("a") == "orders"
    assert m.get("b") == "orders"


def test_validate_column_table_binding_rejects_wrong_column_for_alias() -> None:
    v = SQLValidator()
    tc = {"orders": {"id", "user_id", "amount", "created_at"}}
    sql = "SELECT a.current_a FROM orders a"
    ok, reason = v.validate_column_table_binding(sql, table_columns=tc)
    assert not ok
    assert reason is not None
    assert "current_a" in reason


def test_validate_column_table_binding_ignores_literal_dot_pattern() -> None:
    v = SQLValidator()
    tc = {"orders": {"id", "user_id"}}
    sql = "SELECT id FROM orders o WHERE note = 'a.b'"
    ok, _ = v.validate_column_table_binding(sql, table_columns=tc)
    assert ok


def test_entity_rule_hits_when_question_and_sql_match() -> None:
    pat = re.compile(r"(?i)mill_name\s*=\s*'[^']*一号锅炉", re.DOTALL)
    rules = [
        EntityRule(
            question_contains_any=("一号锅炉",),
            sql_pattern=pat,
            message="mill_name 不应绑定锅炉名称",
        )
    ]
    ok, msg = check_entity_rules(
        "查一号锅炉负荷",
        "SELECT * FROM base_coal_mill WHERE mill_name = '一号锅炉'",
        rules,
    )
    assert not ok
    assert msg is not None
    assert "mill_name" in msg


def test_entity_rule_skips_when_question_has_no_keyword() -> None:
    pat = re.compile(r"mill_name", re.I)
    rules = [
        EntityRule(
            question_contains_any=("一号锅炉",),
            sql_pattern=pat,
            message="x",
        )
    ]
    ok, _ = check_entity_rules("查磨煤机", "SELECT * FROM t WHERE mill_name = '一号锅炉'", rules)
    assert ok


def test_validate_identifiers_ignores_extract_from_current_date() -> None:
    """EXTRACT(... FROM CURRENT_DATE) 不得误判为 unknown tables: current_date。"""
    v = SQLValidator()
    sql = (
        "SELECT t_data_wash_kxsylj.station_name AS station_id, "
        "t_data_wash_kxsylj.project_name AS project_name, "
        "t_data_wash_kxsylj.station_name AS device_name, "
        "t_data_wash_kxsylj.data_time, t_data_wash_kxsylj.pressure "
        "FROM t_data_wash_kxsylj "
        "JOIN t_station ON t_data_wash_kxsylj.project_name = t_station.name "
        "WHERE t_data_wash_kxsylj.project_name = 'F35(张家务)' "
        "AND t_station.area = '大兴区' "
        "AND t_data_wash_kxsylj.data_time >= "
        "DATE(CONCAT(EXTRACT(YEAR FROM CURRENT_DATE)::int, '-11-28')) "
        "AND t_data_wash_kxsylj.data_time < "
        "(DATE(CONCAT(EXTRACT(YEAR FROM CURRENT_DATE)::int, '-11-28')) "
        "+ INTERVAL '1 day') "
        "ORDER BY t_data_wash_kxsylj.station_name, t_data_wash_kxsylj.data_time"
    )
    refs = {SQLValidator._canonical_identifier(t) for t in v.extract_table_refs(sql)}
    assert "current_date" not in refs
    assert "t_data_wash_kxsylj" in refs
    assert "t_station" in refs
    ok, reason = v.validate_identifiers(
        sql,
        allowed_tables={"t_data_wash_kxsylj", "t_station"},
        allowed_columns={
            "station_name",
            "project_name",
            "data_time",
            "pressure",
            "name",
            "area",
        },
    )
    assert ok, reason


def test_extract_table_refs_skips_substring_from() -> None:
    v = SQLValidator()
    sql = (
        "SELECT SUBSTRING(station_name FROM 1 FOR 2) AS prefix, pressure "
        "FROM t_data_wash_kxsylj"
    )
    refs = [SQLValidator._canonical_identifier(t) for t in v.extract_table_refs(sql)]
    assert refs == ["t_data_wash_kxsylj"]

