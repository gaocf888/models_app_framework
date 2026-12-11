"""suggested_filters 强制改写单测。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.nl2sql.suggested_filters_rewrite import rewrite_sql_with_suggested_filters


def test_replace_truncated_name_in_with_full_coverage() -> None:
    sql = (
        "SELECT s.name, s.area FROM t_station AS s "
        "WHERE s.name IN ('F1(王四营)','F2(望京)','F3(天竺)','F4(八仙庄)','F5(平各庄)') "
        "AND s.area LIKE '%朝阳区%'"
    )
    coverage = [
        "F1(王四营)",
        "F2(望京)",
        "F3(天竺)",
        "F27(大鲁店)",
        "F28(金盏)",
        "F29(东窑)",
    ]
    filters = [
        {
            "table": "t_station",
            "column": "area",
            "op": "=",
            "value": "朝阳区",
            "source": "semantic",
        },
        {
            "table": "t_station",
            "column": "name",
            "op": "in",
            "value": coverage,
            "source": "device_station_map",
        },
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    assert "F27(大鲁店)" in out
    assert "F28(金盏)" in out
    assert "F29(东窑)" in out
    assert "F1(王四营)" in out
    assert "s.area = '朝阳区'" in out or "area = '朝阳区'" in out
    assert "area LIKE" not in out
    assert any(n.startswith("suggested_filter_replace:device_station_map:name") for n in notes)
    assert any(n.startswith("suggested_filter_replace:semantic:area") for n in notes)


def test_inject_station_name_in_when_missing() -> None:
    sql = (
        "SELECT f.project_name, f.total_settle FROM t_data_wash_fcb AS f "
        "JOIN t_station AS s ON f.project_name = s.name "
        "WHERE s.area = '朝阳区'"
    )
    filters = [
        {
            "table": "t_data_wash_fcb",
            "column": "station_name",
            "op": "in",
            "value": ["F1-7", "F27-8"],
            "source": "fcb_layer0",
        },
        {
            "table": "t_station",
            "column": "area",
            "op": "=",
            "value": "朝阳区",
            "source": "semantic",
        },
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    assert "station_name IN ('F1-7','F27-8')" in out.replace(" ", "") or (
        "f.station_name IN ('F1-7','F27-8')" in out
    )
    assert any(n.startswith("suggested_filter_inject:fcb_layer0:station_name") for n in notes)


def test_named_project_overrides_not_expand_when_only_semantic_eq() -> None:
    sql = "SELECT * FROM t_data_wash_fcb WHERE project_name = 'F8(周村)'"
    filters = [
        {
            "table": "t_data_wash_fcb",
            "column": "project_name",
            "op": "=",
            "value": "F8(周村)",
            "source": "semantic",
        }
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    assert "project_name = 'F8(周村)'" in out
    assert any("suggested_filter_replace:semantic:project_name" in n for n in notes)


def test_empty_in_skipped() -> None:
    sql = "SELECT * FROM t_data_wash_gnss g JOIN t_station s ON g.project_name=s.name WHERE s.area='通州区'"
    filters = [
        {
            "table": "t_data_wash_gnss",
            "column": "project_name",
            "op": "in",
            "value": [],
            "source": "device_station_map",
        }
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    assert "IN ()" not in out
    assert "g.project_name=s.name" not in out.replace(" ", "")
    assert any(n.startswith("rewrite_site_join:gnss") for n in notes)


def test_rewrite_gnss_join_strips_project_name_and_injects_station_name() -> None:
    sql = (
        "SELECT g.station_name, g.displacement_3d FROM t_data_wash_gnss AS g "
        "JOIN t_station AS s ON g.project_name = s.name "
        "WHERE g.project_name IN ('F15-GNSS','F8-GNSS') AND s.area = '通州区'"
    )
    filters = [
        {
            "table": "t_data_wash_gnss",
            "column": "station_name",
            "op": "in",
            "value": ["F15-GNSS", "SLP01"],
            "source": "device_station_map",
        },
        {
            "table": "t_station",
            "column": "area",
            "op": "=",
            "value": "通州区",
            "source": "semantic",
        },
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    compact = out.replace(" ", "")
    assert "g.project_name=s.name" not in compact
    assert "g.station_name=s.name" in compact or "s.name=g.station_name" in compact
    assert "project_name IN" not in out
    assert "station_name IN ('F15-GNSS','SLP01')" in compact or (
        "g.station_name IN ('F15-GNSS','SLP01')" in out
    )
    assert any(n.startswith("rewrite_site_join:gnss") for n in notes)
    assert any(n == "strip_engineering_project_name" for n in notes)


def test_rewrite_qxz_join_uses_station_code() -> None:
    sql = (
        "SELECT w.temp FROM t_data_wash_qxz AS w "
        "JOIN t_station AS s ON w.project_name = s.name WHERE s.area = '通州区'"
    )
    filters = [
        {
            "table": "t_data_wash_qxz",
            "column": "station_name",
            "op": "in",
            "value": ["F21-气象站"],
            "source": "device_station_map",
        }
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    assert "split_part" in out.lower()
    assert "w.project_name = s.name" not in out
    assert "F21-气象站" in out
    assert any(n.startswith("rewrite_site_join:qxz") for n in notes)


def test_rewrite_gnss_naive_station_name_join_adds_site_code_or() -> None:
    """F2-望京 vs F2(望京)：半对 station_name=name JOIN 须升成站码 OR。"""
    from app.nl2sql.suggested_filters_rewrite import rewrite_engineering_site_join

    sql = (
        "SELECT DISTINCT ON (station_name) t_data_wash_gnss.station_name, "
        "t_data_wash_gnss.data_time, t_data_wash_gnss.displacement_3d, t_station.area "
        "FROM t_data_wash_gnss JOIN t_station "
        "ON t_data_wash_gnss.station_name = t_station.name "
        "WHERE t_station.area = '朝阳区' AND t_data_wash_gnss.station_name = 'F2-望京' "
        "ORDER BY station_name, data_time DESC"
    )
    out, notes = rewrite_engineering_site_join(sql)
    compact = re.sub(r"\s+", "", out)
    assert "rewrite_site_join:gnss" in notes
    assert "ON t_data_wash_gnss.station_name = t_station.name" not in out
    assert "substring" in out.lower()
    assert "t_station.name=t_data_wash_gnss.station_name" in compact or (
        "t_station.name = t_data_wash_gnss.station_name" in out
    )
    assert "OR" in out
    # 幂等：权威形式不再二次改写
    out2, notes2 = rewrite_engineering_site_join(out)
    assert out2 == out
    assert notes2 == []


def test_rewrite_qxz_naive_station_name_join() -> None:
    sql = (
        "SELECT w.temp FROM t_data_wash_qxz AS w "
        "JOIN t_station AS s ON w.station_name = s.name WHERE s.area = '通州区'"
    )
    out, notes = rewrite_sql_with_suggested_filters(sql, None)
    assert any(n.startswith("rewrite_site_join:qxz") for n in notes)
    assert "split_part" in out.lower()
    assert "w.station_name = s.name" not in out.replace("\n", " ")


def test_rewrite_gnss_station_name_eq_code_join() -> None:
    """通州 GNSS：LLM 写成 station_name=t_station.code 时须改成权威站码 OR JOIN。"""
    from app.nl2sql.suggested_filters_rewrite import rewrite_engineering_site_join

    sql = (
        "SELECT DISTINCT ON (g.station_name) g.station_name, g.data_time, g.displacement_3d "
        "FROM t_data_wash_gnss AS g JOIN t_station AS s "
        "ON g.station_name = s.code "
        "WHERE s.area = '通州区' "
        "ORDER BY g.station_name, g.data_time DESC"
    )
    out, notes = rewrite_engineering_site_join(sql)
    assert "rewrite_site_join:gnss" in notes
    assert "s.code" not in out.lower() or "g.station_name = s.code" not in out.replace(" ", "").lower()
    assert "ON g.station_name = s.code" not in out
    assert "substring" in out.lower()
    assert "s.name = g.station_name" in out or "s.name=g.station_name" in out.replace(" ", "")
    assert "OR" in out
    # 改写后不应再留下非法等值 JOIN 键
    assert not re.search(r"(?i)\bg\.station_name\s*=\s*s\.code\b", out)


def test_e2e_chaoyang_dxswj_catalog_rewrite(monkeypatch: pytest.MonkeyPatch) -> None:
    """朝阳区地下水站点清单：链接全量覆盖 + 改写后 IN 含 F27/F28/F29。"""
    monkeypatch.setenv("NL2SQL_BUSINESS_DOMAIN", "subsidence")
    from app.nl2sql.nl2sql_business_profile import (
        clear_nl2sql_business_profile_cache,
        get_nl2sql_business_profile,
    )
    from app.nl2sql.question_scope_models import QuestionIntent, QuestionScopeIntent
    from app.nl2sql.schema_linker import link_schema
    from app.nl2sql.semantic_layer import align_semantics, clear_semantic_assets_cache, load_semantic_assets

    clear_nl2sql_business_profile_cache()
    clear_semantic_assets_cache()
    profile = get_nl2sql_business_profile()
    assert profile is not None
    root = str((Path(__file__).resolve().parents[1] / profile.semantic_dict_path).resolve())
    assets = load_semantic_assets(root)
    assert assets is not None
    q = "请帮我查询朝阳区的地下水监测站点有哪些"
    intent = QuestionIntent(
        raw_question=q,
        scope_question=q,
        time_window=None,
        scope=QuestionScopeIntent(district="朝阳区", device_type="dxswj"),
    )
    binding = align_semantics(q, intent, assets=assets)
    assert binding is not None
    assert "dxswj" in binding.device_types
    assert len(binding.device_coverage_project_names) == 41

    table_columns = {
        "t_data_wash_dxswj": {"deep", "data_time", "project_name"},
        "t_station": {"name", "area", "code", "lon", "lat"},
    }
    linked = link_schema(q, intent, binding, table_columns, allowlist=set(table_columns), assets=assets)
    name_f = [
        f
        for f in linked.suggested_filters
        if f.get("column") == "name" and f.get("source") == "device_station_map"
    ]
    assert name_f and len(name_f[0]["value"]) == 41

    bad_sql = (
        "SELECT s.name, s.code, s.area, s.lon, s.lat FROM t_station AS s "
        "WHERE s.name IN ('F1(王四营)','F2(望京)','F3(天竺)','F4(八仙庄)','F5(平各庄)') "
        "AND s.area LIKE '%朝阳区%'"
    )
    fixed, notes = rewrite_sql_with_suggested_filters(bad_sql, linked.suggested_filters)
    assert "F27(大鲁店)" in fixed
    assert "F28(金盏)" in fixed
    assert "F29(东窑)" in fixed
    assert any("device_station_map:name" in n for n in notes)


def test_strip_legacy_station_id_predicate() -> None:
    sql = (
        "SELECT g.project_name, g.data_time, g.total_settle FROM t_data_wash_gq AS g "
        "JOIN t_station AS s ON g.project_name = s.name "
        "WHERE g.project_name = 'F22(尹家河)' "
        "AND g.data_time >= (CURRENT_DATE - INTERVAL '7 days') "
        "AND g.data_time < CURRENT_DATE AND g.station_id = 'F22' "
        "ORDER BY g.data_time DESC"
    )
    out, notes = rewrite_sql_with_suggested_filters(sql, [])
    assert "station_id" not in out.lower()
    assert "g.project_name = 'F22(尹家河)'" in out
    assert any(n == "strip_legacy_pk:station_id" for n in notes)


def test_station_id_suggested_filter_ignored() -> None:
    sql = "SELECT * FROM t_data_wash_gq g WHERE g.project_name = 'F22(尹家河)'"
    filters = [
        {
            "table": "t_data_wash_gq",
            "column": "station_id",
            "op": "=",
            "value": "F22",
            "source": "semantic",
        }
    ]
    out, notes = rewrite_sql_with_suggested_filters(sql, filters)
    assert "station_id" not in out.lower()
    assert not any("station_id" in n for n in notes if n.startswith("suggested_filter_"))


def test_confirmed_site_strips_foreign_fcb_marks_from_cache_sql() -> None:
    """sql_cache 命中后不得把 F8-10 与 F31(后辛房) AND 在一起。"""
    sql = (
        "SELECT DISTINCT ON (t_data_wash_fcb.station_name) t_data_wash_fcb.station_name "
        "FROM t_data_wash_fcb JOIN t_station ON t_data_wash_fcb.project_name = t_station.name "
        "WHERE t_station.area = '大兴区' "
        "AND t_data_wash_fcb.project_name IN ('F31(后辛房)','F8(周村)') "
        "AND t_data_wash_fcb.station_name IN ('F8-1','F8-10') "
        "ORDER BY t_data_wash_fcb.station_name, t_data_wash_fcb.data_time DESC LIMIT 500"
    )
    filters = [
        {
            "table": "t_data_wash_fcb",
            "column": "project_name",
            "op": "in",
            "value": ["F31(后辛房)", "F8(周村)"],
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
    out, notes = rewrite_sql_with_suggested_filters(
        sql,
        filters,
        confirmed_scope={"station_name": "F31(后辛房)", "station_id": "F31(后辛房)"},
    )
    compact = out.replace(" ", "")
    assert "F8(周村)" not in out
    assert "F8-10" not in out
    assert "F8-1" not in out
    assert "F31(后辛房)" in out
    assert "project_name='F31(后辛房)'" in compact or "project_name = 'F31(后辛房)'" in out
    assert any("strip_foreign_fcb_mark" in n for n in notes)
