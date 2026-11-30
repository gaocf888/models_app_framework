"""从表格或声明式配置生成 bar / pie / line 图表 spec。"""

from __future__ import annotations

from typing import Any


def _first_numeric_col(columns: list[str], rows: list[dict[str, Any]]) -> str | None:
    for col in columns:
        for row in rows[:20]:
            val = row.get(col)
            if val is None:
                continue
            try:
                float(val)
                return col
            except (TypeError, ValueError):
                continue
    return None


def _first_label_col(columns: list[str], numeric: str | None) -> str | None:
    for col in columns:
        if col == numeric:
            continue
        return col
    return columns[0] if columns else None


def _row_columns(rows: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for row in rows[:50]:
        if not isinstance(row, dict):
            continue
        for k in row.keys():
            sk = str(k)
            if sk not in seen:
                seen.add(sk)
                out.append(sk)
    return out


def chart_from_table(
    *,
    table_id: str,
    table_kind: str | None,
    table: dict[str, Any],
    title: str = "",
) -> dict[str, Any] | None:
    if not table_kind or table_kind == "raw":
        return None
    rows = table.get("rows") or []
    columns = table.get("columns") or []
    if not rows or not columns:
        return None
    numeric = _first_numeric_col(columns, rows)
    label = _first_label_col(columns, numeric)
    if not label or not numeric:
        return None
    data: list[dict[str, Any]] = []
    for row in rows[:30]:
        if not isinstance(row, dict):
            continue
        try:
            y = float(row.get(numeric))
        except (TypeError, ValueError):
            continue
        data.append({"category": str(row.get(label, "")), "value": y})
    if not data:
        return None
    chart_title = title or table.get("title") or table_id
    if table_kind == "proportion":
        return {
            "id": f"{table_id}_pie",
            "chart_type": "pie",
            "title": chart_title,
            "spec": {
                "angleField": "value",
                "colorField": "category",
                "data": data,
            },
        }
    if table_kind == "classification":
        bar_data = [{"zone": d["category"], "count": d["value"]} for d in data]
        return {
            "id": f"{table_id}_bar",
            "chart_type": "bar",
            "title": chart_title,
            "spec": {
                "xField": "zone",
                "yField": "count",
                "data": bar_data,
            },
        }
    return None


def _normalize_y_fields(y_fields: list[Any] | None) -> list[dict[str, str]]:
    """y_fields: [\"online_rate\"] 或 [{\"field\":\"online_rate\",\"name\":\"在线率(%)\"}]。"""
    out: list[dict[str, str]] = []
    for item in y_fields or []:
        if isinstance(item, dict):
            field = str(item.get("field") or item.get("key") or "").strip()
            if not field:
                continue
            name = str(item.get("name") or item.get("label") or field).strip() or field
            out.append({"field": field, "name": name})
        else:
            field = str(item or "").strip()
            if field:
                out.append({"field": field, "name": field})
    return out


def chart_from_config(
    *,
    chart_id: str,
    chart_type: str,
    title: str,
    rows: list[dict[str, Any]],
    x_field: str = "",
    y_field: str = "",
    series_field: str = "",
    y_fields: list[Any] | None = None,
    max_points: int = 60,
    y_left: dict[str, Any] | None = None,
    y_right: dict[str, Any] | None = None,
    placeholder: bool = False,
) -> dict[str, Any] | None:
    """声明式 bar / pie / line / dual_axis / map_placeholder（成功出图为 map_image）。"""
    ctype = (chart_type or "bar").strip().lower()
    limit = max(1, int(max_points))

    if ctype in ("map_placeholder", "map_image"):
        from app.analysis_agent.renderers.offline_map import (
            png_to_base64,
            render_subsidence_map_png,
            stations_from_layer0_rows,
        )

        mapped = stations_from_layer0_rows(rows)
        stations = [
            {
                "project_name": str(s.get("project_name") or s.get("id") or ""),
                "lon": s.get("lon"),
                "lat": s.get("lat"),
                "delta_mm": s.get("delta_mm"),
            }
            for s in mapped
        ]
        chart_title = title or chart_id
        png, renderer = render_subsidence_map_png(rows, title=chart_title)
        if png:
            return {
                "id": chart_id,
                "chart_type": "map_image",
                "title": chart_title,
                "placeholder": False,
                "image_mime": "image/png",
                "image_base64": png_to_base64(png),
                "spec": {
                    "title": chart_title,
                    "stations": stations,
                    "renderer": renderer,
                },
            }
        return {
            "id": chart_id,
            "chart_type": "map_placeholder",
            "title": chart_title,
            "placeholder": True,
            "spec": {
                "title": chart_title,
                "stations": stations,
                "renderer": renderer,
            },
        }

    if ctype == "dual_axis":
        left = y_left or {}
        right = y_right or {}
        xf = x_field or "x"
        lf = str(left.get("field") or "settle_mm")
        rf = str(right.get("field") or "aux_value")
        data: list[dict[str, Any]] = []
        sample: dict[str, Any] = {}
        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            try:
                lv = float(row.get(lf))
                rv = float(row.get(rf))
            except (TypeError, ValueError):
                continue
            if not sample:
                sample = row
            data.append({"x": str(row.get(xf, "")), "left": lv, "right": rv})
        right_name = str(sample.get("aux_name") or right.get("name") or "右轴")
        right_unit = str(sample.get("aux_unit") or right.get("unit") or "")
        left_legend = str(sample.get("left_legend") or left.get("legend") or left.get("name") or "分层标")
        right_legend = str(
            sample.get("right_legend") or right.get("legend") or right_name or "对比"
        )
        return {
            "id": chart_id,
            "chart_type": "dual_axis",
            "title": title or chart_id,
            "placeholder": bool(placeholder or not data),
            "spec": {
                "xField": "x",
                "yLeft": {
                    "field": "left",
                    "name": str(left.get("name") or "累计沉降"),
                    "unit": str(left.get("unit") or "mm"),
                    "legend": left_legend,
                },
                "yRight": {
                    "field": "right",
                    "name": right_name,
                    "unit": right_unit,
                    "legend": right_legend,
                },
                "series": data,
            },
        }

    if not rows:
        return None
    columns = _row_columns(rows)
    if not columns:
        return None

    multi_y = _normalize_y_fields(y_fields if isinstance(y_fields, list) else None)
    if multi_y and ctype == "bar":
        xf = x_field if x_field in columns else (_first_label_col(columns, None) or "")
        if not xf:
            return None
        series_list: list[dict[str, Any]] = []
        categories: list[str] = []
        for yf in multi_y:
            field = yf["field"]
            if field not in columns:
                continue
            pts: list[dict[str, Any]] = []
            for row in rows[:limit]:
                if not isinstance(row, dict):
                    continue
                try:
                    val = float(row.get(field))
                except (TypeError, ValueError):
                    continue
                pts.append({"x": str(row.get(xf, "")), "y": val})
            if not pts:
                continue
            if not categories:
                categories = [str(p["x"]) for p in pts]
            values = [p["y"] for p in pts]
            series_list.append(
                {
                    "name": yf["name"],
                    "type": "bar",
                    "data": values,
                    "values": values,
                }
            )
        if not series_list:
            return None
        echarts_series = [
            {"name": s["name"], "type": "bar", "data": list(s["data"])} for s in series_list
        ]
        # 三率类百分图：纵轴 0–100，刻度 20；柱值已在 series.data / values 中供前端标柱顶
        y_axis = {
            "type": "value",
            "name": "%",
            "min": 0,
            "max": 100,
            "interval": 20,
        }
        return {
            "id": chart_id,
            "chart_type": "bar",
            "title": title or chart_id,
            "spec": {
                "xField": "x",
                "yField": "y",
                "seriesField": "name",
                "grouped": True,
                "categories": categories,
                "series": series_list,
                "option": {
                    "legend": {"data": [s["name"] for s in series_list]},
                    "xAxis": {"type": "category", "data": categories},
                    "yAxis": y_axis,
                    "series": echarts_series,
                },
            },
        }

    y = y_field if y_field in columns else (_first_numeric_col(columns, rows) or "")
    x = x_field if x_field in columns else (_first_label_col(columns, y) or "")
    if not x or not y:
        return None
    series = series_field if series_field and series_field in columns else ""

    ctype = (chart_type or "bar").strip().lower()
    limit = max(1, int(max_points))

    if ctype == "pie":
        data: list[dict[str, Any]] = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            try:
                val = float(row.get(y))
            except (TypeError, ValueError):
                continue
            data.append({"category": str(row.get(x, "")), "value": val})
        if not data:
            return None
        return {
            "id": chart_id,
            "chart_type": "pie",
            "title": title or chart_id,
            "spec": {
                "angleField": "value",
                "colorField": "category",
                "data": data,
            },
        }

    if ctype == "line":
        if series:
            series_map: dict[str, list[dict[str, Any]]] = {}
            for row in rows[: limit * 3]:
                if not isinstance(row, dict):
                    continue
                try:
                    val = float(row.get(y))
                except (TypeError, ValueError):
                    continue
                sname = str(row.get(series, "") or "series")
                series_map.setdefault(sname, []).append(
                    {"x": str(row.get(x, "")), "y": val}
                )
            if not series_map:
                return None
            # 统一横轴类别：前端 line 多系列按数组下标对齐，必须各系列同序同长
            cat_order: list[str] = []
            seen_cat: set[str] = set()
            for pts in series_map.values():
                for p in pts:
                    cx = str(p.get("x") or "")
                    if cx and cx not in seen_cat:
                        seen_cat.add(cx)
                        cat_order.append(cx)
            try:
                cat_order = sorted(cat_order)
            except TypeError:
                pass
            cat_order = cat_order[:limit]
            series_list = []
            for name, pts in series_map.items():
                if not pts:
                    continue
                by_x = {str(p.get("x") or ""): p.get("y") for p in pts}
                series_list.append(
                    {
                        "name": name,
                        "data": [
                            {"x": c, "y": by_x[c]} if c in by_x else {"x": c, "y": None}
                            for c in cat_order
                        ],
                    }
                )
            return {
                "id": chart_id,
                "chart_type": "line",
                "title": title or chart_id,
                "spec": {
                    "xField": "x",
                    "yField": "y",
                    "seriesField": "name",
                    "categories": cat_order,
                    "series": series_list,
                },
            }
        data_line: list[dict[str, Any]] = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            try:
                val = float(row.get(y))
            except (TypeError, ValueError):
                continue
            data_line.append({"x": str(row.get(x, "")), "y": val})
        if not data_line:
            return None
        return {
            "id": chart_id,
            "chart_type": "line",
            "title": title or chart_id,
            "spec": {
                "xField": "x",
                "yField": "y",
                "data": data_line,
            },
        }

    # bar（默认）
    data_bar: list[dict[str, Any]] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        try:
            val = float(row.get(y))
        except (TypeError, ValueError):
            continue
        data_bar.append({"zone": str(row.get(x, "")), "count": val})
    if not data_bar:
        return None
    return {
        "id": chart_id,
        "chart_type": "bar",
        "title": title or chart_id,
        "spec": {
            "xField": "zone",
            "yField": "count",
            "data": data_bar,
        },
    }
