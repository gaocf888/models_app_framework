"""assemble grain / HUD 开关。"""

from __future__ import annotations

from app.data_query_agent.acquire import AcquireItemResult, AcquireResult
from app.data_query_agent.assemble import assemble_result
from app.data_query_agent.catalog import clear_library_catalog_cache, get_library_catalog
from app.data_query_agent.scope_intent import infer_result_grain, resolve_scope_intent


def test_infer_district_grain() -> None:
    assert infer_result_grain("各区平均沉降") == "district"
    assert infer_result_grain("哪些行政区近期沉降相对偏大？") == "district"
    assert infer_result_grain("哪些区沉降偏大") == "district"
    assert infer_result_grain("朝阳区最新分层标") == "station"


def test_assemble_district_enables_entity_hud() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("各区平均沉降", lib)
    assert scope.grain == "district"
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT area FROM t_data_wash_fcb",
            rows=[{"area": "朝阳区", "total_settle": -12.0, "station_count": 3}],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT area, data_time, total_settle FROM t_data_wash_fcb",
            rows=[
                {"area": "朝阳区", "data_time": "2025-01-01", "total_settle": -10.0},
                {"area": "朝阳区", "data_time": "2026-01-01", "total_settle": -12.0},
            ],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=False,
    )
    assert payload["result_grain"] == "district"
    assert payload["hud_enabled"] is True
    assert payload["hud_by_station"] == {}
    row = payload["list"][0]
    assert row["hud_entity_type"] == "district"
    assert row["hud_entity_id"] == "朝阳区"
    assert row["hud_available"] is True
    panel = payload["hud_by_entity"]["朝阳区"]
    assert panel["entity_type"] == "district"
    assert panel["series"]["agg"] == "avg"
    assert panel["blocks"]["geology"]["status"] == "unavailable"
    assert panel["blocks"]["strategy"]["status"] == "unavailable"
    assert len(panel["series"]["points"]) == 2
    # 禁止用站点序列冒充区 HUD
    assert "JZGZ" not in payload["hud_by_entity"]


def test_assemble_district_ignores_station_series() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("各区平均沉降", lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT area FROM t_data_wash_fcb",
            rows=[{"area": "朝阳区", "total_settle": -12.0, "station_count": 3}],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT station_id FROM t_data_wash_fcb",
            rows=[{"station_id": "JZGZ", "data_time": "2026-01-01", "total_settle": -99.0}],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=False,
    )
    assert payload["hud_by_entity"]["朝阳区"]["series"]["points"] == []


def test_assemble_lithology_warning() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("朝阳区岩性第3层分层标", lib)
    assert scope.lithology_warning is True
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT * FROM t_data_wash_fcb",
            rows=[{"station_id": "JZGZ", "station_name": "金盏公交", "area": "朝阳区", "total_settle": -1}],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT station_id, data_time, total_settle FROM t_data_wash_fcb",
            rows=[{"station_id": "JZGZ", "data_time": "2026-01-01", "total_settle": -1}],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=False,
    )
    assert "lithology_unsupported" in payload["warnings"]
    assert "layer_unsupported" in payload["warnings"]
    assert payload["hud_by_entity"]["JZGZ"]["blocks"]["geology"]["status"] == "unavailable"


def test_assemble_district_truncation(monkeypatch) -> None:
    from app.core.config import get_app_config

    get_app_config.cache_clear()
    monkeypatch.setattr(get_app_config().data_query_agent, "hud_max_districts", 1)
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("各区平均沉降", lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT area FROM t_data_wash_fcb",
            rows=[
                {"area": "朝阳区", "total_settle": -12.0, "station_count": 3},
                {"area": "大兴区", "total_settle": -8.0, "station_count": 2},
            ],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT area, data_time, total_settle FROM t_data_wash_fcb",
            rows=[
                {"area": "朝阳区", "data_time": "2026-01-01", "total_settle": -12.0},
                {"area": "大兴区", "data_time": "2026-01-01", "total_settle": -8.0},
            ],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=False,
    )
    assert "hud_series_truncated" in payload["warnings"]
    assert payload["list"][0]["hud_available"] is True
    assert payload["list"][1]["hud_available"] is False
    assert "朝阳区" in payload["hud_by_entity"]
    assert "大兴区" not in payload["hud_by_entity"]


def test_assemble_city_entity() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("全市平均沉降", lib)
    assert scope.grain == "city"
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT AVG(total_settle)",
            rows=[{"total_settle": -8.0, "station_count": 20}],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT data_time, total_settle",
            rows=[{"data_time": "2026-01-01", "total_settle": -8.0}],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=False,
    )
    assert payload["hud_enabled"] is True
    assert payload["list"][0]["hud_entity_id"] == "beijing"
    assert payload["list"][0]["area"] == "全市"
    assert payload["hud_by_entity"]["beijing"]["series"]["agg"] == "avg"
    assert payload["hud_by_station"] == {}


def test_assemble_station_enables_hud() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("朝阳区最新分层标", lib)
    scope.annual_window = {
        "start": "2020-01-01 00:00:00",
        "end": "2026-12-31 23:59:59",
        "source": "intent",
        "tag": "",
    }
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT * FROM t_data_wash_fcb",
            rows=[
                {
                    "station_id": "JZGZ",
                    "station_name": "金盏公交",
                    "area": "朝阳区",
                    "total_settle": -418.5,
                    "data_time": "2026-08-01",
                }
            ],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT * FROM t_data_wash_fcb",
            rows=[
                {"station_id": "JZGZ", "data_time": "2020-01-01", "total_settle": -10.2},
                {"station_id": "JZGZ", "data_time": "2021-01-01", "total_settle": -90.0},
            ],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=True,
    )
    assert payload["hud_enabled"] is True
    assert payload["list"][0]["hud_available"] is True
    assert payload["list"][0]["hud_entity_type"] == "station"
    assert payload["list"][0]["hud_entity_id"] == "JZGZ"
    assert "JZGZ" in payload["hud_by_station"]
    assert payload["hud_by_entity"]["JZGZ"]["blocks"]["geology"]["status"] == "unavailable"
    assert payload["sql"]["q_list"]
    assert "annual_settle_mm" not in payload["list"][0]


def test_assemble_hud_truncation(monkeypatch) -> None:
    from app.core.config import get_app_config

    get_app_config.cache_clear()
    monkeypatch.setattr(get_app_config().data_query_agent, "hud_max_stations", 1)
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("朝阳区最新分层标", lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT * FROM t_data_wash_fcb",
            rows=[
                {"station_id": "A", "station_name": "A站", "area": "朝阳区", "total_settle": -1},
                {"station_id": "B", "station_name": "B站", "area": "朝阳区", "total_settle": -2},
            ],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT * FROM t_data_wash_fcb",
            rows=[
                {"station_id": "A", "data_time": "2026-01-01", "total_settle": -1},
                {"station_id": "B", "data_time": "2026-01-01", "total_settle": -2},
            ],
        ),
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=True,
        expose_sql=False,
    )
    assert "hud_series_truncated" in payload["warnings"]
    assert payload["list"][0]["hud_available"] is True
    assert payload["list"][1]["hud_available"] is False
    assert "A" in payload["hud_by_station"]
    assert "B" not in payload["hud_by_station"]


def test_path1_scope_chaoyang() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("朝阳区年沉降比较大的监测点", lib)
    assert scope.confirmed_scope.get("district") == "朝阳区"
    assert scope.confirmed_scope.get("device_type") == "fcb"


def test_path2_scope_daxing() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("大兴区有哪些分层监测点？", lib)
    assert scope.confirmed_scope.get("district") == "大兴区"


def test_assemble_gnss_not_total_settle() -> None:
    cat = get_library_catalog()
    lib = cat.get("gnss")
    assert lib is not None
    keys = {c.key for c in lib.columns}
    assert "total_settle_mm" not in keys
    assert "displacement_3d" in keys


def test_assemble_qxz_series_list() -> None:
    clear_library_catalog_cache()
    cat = get_library_catalog()
    lib = cat.get("qxz")
    assert lib is not None
    assert [m.id for m in lib.series_metrics] == ["temp", "real_time_rain"]
    scope = resolve_scope_intent("朝阳区气象", lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT * FROM t_data_wash_qxz",
            rows=[{"station_id": "Q1", "station_name": "气象1", "area": "朝阳区", "temp": 12.0}],
        ),
        series_item=AcquireItemResult(
            plan_item_id="q_hud_series",
            ok=True,
            sql="SELECT station_id, data_time, temp, real_time_rain",
            rows=[
                {"station_id": "Q1", "data_time": "2026-01-01", "temp": 10.0, "real_time_rain": 1.2},
                {"station_id": "Q1", "data_time": "2026-01-02", "temp": 12.0, "real_time_rain": 0.0},
            ],
        ),
    )
    payload = assemble_result(
        library=lib, scope=scope, acquire=acquire, include_hud=True, expose_sql=False
    )
    panel = payload["hud_by_entity"]["Q1"]
    assert panel["series"]["metric"] == "temp"
    ids = [s["id"] for s in panel["series_list"]]
    assert ids == ["temp", "real_time_rain"]
    assert len(panel["series_list"][1]["points"]) == 2


def test_scope_explicit_district_overrides_nl() -> None:
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    scope = resolve_scope_intent("朝阳区最新分层标", lib, district="大兴区")
    assert scope.confirmed_scope.get("district") == "大兴区"
    assert "scope_nl_overridden" in (scope.warnings or [])


def test_scope_drops_foreign_device_id_keeps_nl_site() -> None:
    """上一问光纤设备号 GX-115 不得与问句场地 AND 进地下水 SQL。"""
    from app.data_query_agent.acquire import _filters

    cat = get_library_catalog()
    lib = cat.get("dxswj")
    assert lib is not None
    scope = resolve_scope_intent(
        "张家务最新的地下水的监测数据",
        lib,
        station_id="GX-115",
    )
    cs = scope.confirmed_scope
    assert cs.get("station_name") == "F35(张家务)"
    assert cs.get("station_id") == "F35(张家务)"
    assert "GX-115" not in (cs.get("station_id") or "")
    assert "scope_device_id_dropped" in (scope.warnings or [])
    filters = _filters(scope) or {}
    assert filters.get("station_id") == "F35(张家务)"
    assert filters.get("station_name") == "F35(张家务)"
    assert "GX-115" not in str(filters.values())


def test_scope_tree_site_id_still_applies() -> None:
    cat = get_library_catalog()
    lib = cat.get("dxswj")
    assert lib is not None
    scope = resolve_scope_intent("最新的地下水的监测数据", lib, station_id="F35(张家务)")
    assert scope.confirmed_scope.get("station_id") == "F35(张家务)"
    assert scope.confirmed_scope.get("station_name") == "F35(张家务)"
    assert "scope_device_id_dropped" not in (scope.warnings or [])


def test_scope_gnss_station_name_site_kept() -> None:
    cat = get_library_catalog()
    lib = cat.get("gnss")
    assert lib is not None
    scope = resolve_scope_intent("最新的GNSS监测数据", lib, station_id="F15-GNSS")
    assert scope.confirmed_scope.get("station_id") == "F15-GNSS"
    assert "scope_device_id_dropped" not in (scope.warnings or [])


def test_assemble_period_mode_shows_period_not_annual() -> None:
    """本月等区间窗：列表展示 period_settle_mm，表头不含年沉降。"""
    clear_library_catalog_cache()
    cat = get_library_catalog()
    lib = cat.get("fcb")
    assert lib is not None
    assert lib.period_key == "period_settle_mm"
    scope = resolve_scope_intent("请帮我查询F2(望京)本月的沉降量", lib)
    from app.data_query_agent.acquire import is_period_time

    assert is_period_time(scope) is True
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT period_settle_mm FROM t_data_wash_fcb",
            rows=[
                {
                    "station_id": "F2(望京)",
                    "station_name": "F2(望京)",
                    "area": "朝阳区",
                    "total_settle_mm": -100.0,
                    "period_settle_mm": -1.5,
                    "data_time": "2026-10-15",
                }
            ],
        ),
        series_item=None,
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=False,
        expose_sql=False,
    )
    col_keys = [c["key"] for c in payload["columns"]]
    assert "period_settle_mm" in col_keys
    assert "annual_settle_mm" not in col_keys
    assert any("周期沉降变化" in str(c["title"]) for c in payload["columns"])
    assert payload["list"][0]["period_settle_mm"] == -1.5
    assert "annual_settle_mm" not in payload["list"][0]


def test_assemble_dxswj_period_shows_elevation_delta() -> None:
    """监测数据变化量：埋深差 + 水位标高差都展示。"""
    clear_library_catalog_cache()
    cat = get_library_catalog()
    lib = cat.get("dxswj")
    assert lib is not None
    query = "请帮我查询当前站点上周的监测数据变化量"
    scope = resolve_scope_intent(query, lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT 1",
            rows=[
                {
                    "station_id": "D37-1",
                    "project_name": "F37(沙河)",
                    "device_name": "D37-1",
                    "station_name": "D37-1",
                    "area": "昌平区",
                    "deep": 8.095,
                    "period_deep": -0.033,
                    "elevation": 21.4,
                    "period_elevation": 0.12,
                    "data_time": "2026-12-04 23:00:00",
                }
            ],
        ),
        series_item=None,
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=False,
        expose_sql=False,
        query=query,
    )
    keys = [c["key"] for c in payload["columns"]]
    assert "deep" in keys
    assert "period_deep" in keys
    assert "elevation" in keys
    assert "period_elevation" in keys
    assert "annual_deep" not in keys
    row = payload["list"][0]
    assert row["period_deep"] == -0.033
    assert row["period_elevation"] == 0.12
    assert row["elevation"] == 21.4


def test_assemble_dxswj_elevation_only_hides_deep() -> None:
    """水位标高变化量：只留标高列，不展示埋深。"""
    clear_library_catalog_cache()
    cat = get_library_catalog()
    lib = cat.get("dxswj")
    assert lib is not None
    query = "请帮我查询当前站点上周的水位标高的变化量"
    scope = resolve_scope_intent(query, lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT 1",
            rows=[
                {
                    "station_id": "D37-1",
                    "project_name": "F37(沙河)",
                    "device_name": "D37-1",
                    "station_name": "D37-1",
                    "area": "昌平区",
                    "elevation": 21.4,
                    "period_elevation": 0.12,
                    "data_time": "2026-12-04 23:00:00",
                }
            ],
        ),
        series_item=None,
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=False,
        expose_sql=False,
        query=query,
    )
    keys = [c["key"] for c in payload["columns"]]
    assert "elevation" in keys
    assert "period_elevation" in keys
    assert "deep" not in keys
    assert "period_deep" not in keys
    assert "annual_deep" not in keys
    row = payload["list"][0]
    assert "deep" not in row
    assert row["period_elevation"] == 0.12


def test_assemble_kxsylj_snapshot_site_and_device_no_annual() -> None:
    clear_library_catalog_cache()
    cat = get_library_catalog()
    lib = cat.get("kxsylj")
    assert lib is not None
    scope = resolve_scope_intent("周村最新的孔隙水压力的监测数据", lib)
    acquire = AcquireResult(
        ok=True,
        list_item=AcquireItemResult(
            plan_item_id="q_list",
            ok=True,
            sql="SELECT 1",
            rows=[
                {
                    "station_id": 33554,
                    "project_name": "F8(周村)",
                    "device_name": "K8-1",
                    "station_name": "K8-1",
                    "area": "平谷区",
                    "pressure": 1498.243,
                    "annual_pressure": -1327.067,
                    "data_time": "2026-11-14T23:00:00",
                }
            ],
        ),
        series_item=None,
    )
    payload = assemble_result(
        library=lib,
        scope=scope,
        acquire=acquire,
        include_hud=False,
        expose_sql=False,
        query="周村最新的孔隙水压力的监测数据",
    )
    titles = {c["key"]: c["title"] for c in payload["columns"]}
    assert titles.get("station_name") == "监测站名称"
    assert titles.get("device_name") == "监测设备"
    assert "annual_pressure" not in titles
    assert "period_pressure" not in titles
    row = payload["list"][0]
    assert row["station_name"] == "F8(周村)"
    assert row["device_name"] == "K8-1"
    assert "annual_pressure" not in row
