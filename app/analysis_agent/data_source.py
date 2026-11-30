"""报告沉降取数源：准实时长表 vs 人工清洗一站一表。

与查询台 browse ``data_source`` 对齐：``realtime`` | ``calibrated``。
日/周/月默认 realtime；季/年默认 calibrated。显式传入优先。
运维 om_result 不受本开关影响。
"""

from __future__ import annotations

from typing import Any, Literal

ReportDataSource = Literal["realtime", "calibrated"]

_DEFAULT_CALIBRATED_TYPES = frozenset({"subsidence_quarterly", "subsidence_yearly"})

# 走一站一表适配器的沉降 SQL（不含 om_*）
CALIBRATED_SQL_FILES = frozenset(
    {
        "fcb_period_endpoints.sql",
        "period_probe_paired.sql",
        "period_probe_max_time.sql",
        "forecast_series_fcb.sql",
        "forecast_series_dxswj.sql",
        "forecast_series_kxsylj.sql",
        "forecast_series_qxz.sql",
        "typical_series_fcb.sql",
        "typical_series_dxswj.sql",
        "typical_series_kxsylj.sql",
        "typical_series_qxz.sql",
        "typical_series_gnss.sql",
    }
)

# 清洗配置无对应库：返回空行（禁止 silent 回落准实时）
CALIBRATED_EMPTY_SQL_FILES = frozenset(
    {
        "forecast_series_qxz.sql",
        "typical_series_qxz.sql",
        "typical_series_gnss.sql",
    }
)


def parse_report_data_source(raw: Any) -> ReportDataSource | None:
    """解析显式值；空/None 表示未传。非法值抛 ValueError。"""
    if raw is None:
        return None
    raw_s = str(raw).strip()
    if not raw_s:
        return None
    text = raw_s.lower()
    if text in {"realtime", "default", "public"} or raw_s in {"准实时"}:
        return "realtime"
    if text in {"calibrated", "checked", "manual", "wash"} or raw_s in {"人工清洗", "清洗"}:
        return "calibrated"
    raise ValueError(f"invalid_data_source:{raw}")


def default_report_data_source(analysis_type: str) -> ReportDataSource:
    if (analysis_type or "").strip() in _DEFAULT_CALIBRATED_TYPES:
        return "calibrated"
    return "realtime"


def resolve_report_data_source(
    analysis_type: str,
    options: dict[str, Any] | None = None,
) -> ReportDataSource:
    opts = options if isinstance(options, dict) else {}
    explicit = None
    try:
        explicit = parse_report_data_source(opts.get("data_source"))
    except ValueError:
        # 已在 Options 模型校验；此处兜底 realtime
        return default_report_data_source(analysis_type)
    if explicit is not None:
        return explicit
    # _resolved 内回写的最终值
    resolved = opts.get("_resolved")
    if isinstance(resolved, dict):
        try:
            nested = parse_report_data_source(resolved.get("data_source"))
            if nested is not None:
                return nested
        except ValueError:
            pass
    return default_report_data_source(analysis_type)


def is_calibrated_sql_file(sql_file: str) -> bool:
    name = (sql_file or "").strip().lower()
    return name in CALIBRATED_SQL_FILES


def data_source_label_zh(source: ReportDataSource) -> str:
    return "人工清洗数据" if source == "calibrated" else "准实时数据"
