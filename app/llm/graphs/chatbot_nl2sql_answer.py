"""智能客服 NL2SQL 分支：查数后 Markdown 收紧分析（可选 LLM）与友好容错。"""

from __future__ import annotations

import asyncio
import inspect
import os
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, List
from uuid import UUID

from app.core.config import get_app_config
from app.core.logging import get_logger
from app.llm.graphs.chatbot_business_profile import get_chatbot_business_profile
from app.llm.graphs.chatbot_nl2sql_display import (
    CHATBOT_NL2SQL_DEVICE_PERIOD_HINT,
    CHATBOT_NL2SQL_DEVICE_SNAPSHOT_HINT,
    CHATBOT_NL2SQL_DISTRICT_PERIOD_AGG_HINT,
    CHATBOT_NL2SQL_GNSS_QXZ_PERIOD_HINT,
    CHATBOT_NL2SQL_GNSS_QXZ_SNAPSHOT_HINT,
    CHATBOT_NL2SQL_SELECT_DISPLAY_RULES,
    apply_chatbot_nl2sql_column_titles,
    filter_chatbot_nl2sql_display_rows,
)
from app.llm.prompt_registry import PromptTemplateRegistry
from app.models.nl2sql import NL2SQLQueryRequest
from app.nl2sql.errors import NL2SQLExecutionError
from app.services.nl2sql_service import NL2SQLService

logger = get_logger(__name__)

_MAX_ROWS_IN_PROMPT_FALLBACK = 80
# 注入分析 LLM 的行数上限（远小于展示上限，避免超窗 400 / 读超时）
_ANALYSIS_PROMPT_MAX_ROWS_DEFAULT = 12
# 用户可见 Markdown 表回退时的行数上限（明细过多时避免刷屏）
_UI_TABLE_MAX_ROWS = 25
_META_SAMPLE_ROWS = 30
_ANALYSIS_PROMPT_MAX_CHARS = 10000
# 注入分析 LLM 的列数上限（宽表如超温明细易拖慢生成）
_ANALYSIS_PROMPT_MAX_COLS = 10
# 优先保留的列名关键字（序号越小越优先；宽表按最优命中分排序后截断）
_ANALYSIS_COL_PRIORITY_KEYS_BOILER = (
    "最高",
    "壁温",
    "限值",
    "时长",
    "开始",
    "结束",
    "负荷",
    "压力",
    "测点",
    "锅炉",
    "机组",
    "排号",
    "管号",
    "超温",
    "时间",
    "设备",
    "管屏",
    "name",
    "temp",
    "time",
    "load",
)

_ANALYSIS_COL_PRIORITY_KEYS_SUBSIDENCE = (
    "行政区",
    "区县",
    "站点",
    "监测点",
    "点名",
    "累计沉降",
    "周期沉降",
    "period_settle",
    "年沉降",
    "沉降量",
    "沉降速率",
    "total_settle",
    "埋深",
    "水位",
    "孔压",
    "位移",
    "时间",
    "data_time",
    "观测",
    "name",
    "time",
)

# 兼容旧引用；运行时列优先级/错误文案走 _active_*（按 CHATBOT_DOMAIN 切换）。
_ANALYSIS_COL_PRIORITY_KEYS = _ANALYSIS_COL_PRIORITY_KEYS_BOILER

_DEFAULT_USER_ERROR_MESSAGE_BOILER = (
    "暂时无法完成本次数据查询，请尝试缩小范围（如指定锅炉、时间）或改用知识库问答。"
    "若问题持续，请联系管理员并提供提问时间。"
)

_DEFAULT_USER_ERROR_MESSAGE_SUBSIDENCE = (
    "暂时无法完成本次监测数据查询，请尝试缩小范围（如行政区/站点、时间或监测类型）或改用知识库问答。"
    "若问题持续，请联系管理员并提供提问时间。"
)

# 兼容旧引用；请用 _active_default_user_error() / _active_user_error_messages()。
_DEFAULT_USER_ERROR_MESSAGE = _DEFAULT_USER_ERROR_MESSAGE_BOILER

_USER_ERROR_MESSAGES_BOILER: dict[str, str] = {
    "unknown_column": (
        "暂时无法完成本次数据查询（查询字段配置异常，已记录）。"
        "请尝试缩小查询范围或改用知识库问答。"
    ),
    "unknown_table": (
        "暂时无法完成本次数据查询（相关数据表未配置或不可用，已记录）。"
        "请尝试缩小查询范围或改用知识库问答。"
    ),
    "sql_syntax_error": (
        "暂时无法完成本次数据查询（查询语句未能正确生成，已记录）。"
        "请换一种方式描述要查的台账或记录条件。"
    ),
    "db_access_denied": (
        "暂时无法完成本次数据查询（数据访问权限异常，已记录）。请联系管理员。"
    ),
    "default": _DEFAULT_USER_ERROR_MESSAGE_BOILER,
}

_USER_ERROR_MESSAGES_SUBSIDENCE: dict[str, str] = {
    "unknown_column": (
        "暂时无法完成本次监测数据查询（查询字段配置异常，已记录）。"
        "请尝试缩小行政区/站点或时间范围，或改用知识库问答。"
    ),
    "unknown_table": (
        "暂时无法完成本次监测数据查询（相关监测表未配置或不可用，已记录）。"
        "请尝试缩小查询范围或改用知识库问答。"
    ),
    "sql_syntax_error": (
        "暂时无法完成本次监测数据查询（查询语句未能正确生成，已记录）。"
        "请换一种方式描述要查的行政区、站点、时间或监测类型（如分层标）。"
    ),
    "db_access_denied": (
        "暂时无法完成本次监测数据查询（数据访问权限异常，已记录）。请联系管理员。"
    ),
    "default": _DEFAULT_USER_ERROR_MESSAGE_SUBSIDENCE,
}

# 兼容旧引用；运行时请用 _active_user_error_messages()。
_USER_ERROR_MESSAGES = _USER_ERROR_MESSAGES_BOILER

_EMPTY_ROWS_FIXED_MESSAGE = (
    "查询已执行，当前条件下没有返回数据行。\n\n"
    "若预期应有数据，请检查筛选条件或确认业务库是否已同步。"
)

_GEN_FAILED_MESSAGE_BOILER = (
    "未能生成有效的 SQL 查询。请换一种方式描述要查的台账或记录条件，或改用知识库问答。"
)
_GEN_FAILED_MESSAGE_SUBSIDENCE = (
    "未能生成有效的监测数据查询。请换一种方式描述行政区/站点、时间或监测类型（如分层标），或改用知识库问答。"
)

# 分析 LLM 仅写散文；程序插表明细。概括与解读之间用该标记分隔（单独成行）。
NL2SQL_INSIGHT_MARKER = "<<<INSIGHT>>>"

_DEFAULT_ANALYSIS_SYSTEM = (
    "你是数据助手。下方查询结果是已执行完的事实源，只能基于其中字段与数值做中文整理与分析，"
    "禁止编造数字或库外因果；禁止输出 SQL；禁止输出 Markdown 表格（明细表由系统插入）。"
    "输出版式：先写一段概括；然后单独一行输出分隔符 "
    + NL2SQL_INSIGHT_MARKER
    + " ；再写一段业务解读（无依据可省略解读与分隔符）。"
    "正文中不得出现任何 Markdown 标题行（#/##/###）或单独成行的板块名。"
    "概括中若提及展示条数，须与事实源提供的样本行数一致。"
    "禁止「注意/注意事项」独立章节与客套收尾；"
    "禁止建议用户补充字段、补充历史数据或扩大分析范围（列由系统生成，非用户手填）；只解读已给出且与问句相关的内容。"
)

_DEFAULT_ANALYSIS_SYSTEM_SUBSIDENCE = (
    "你是地面沉降监测数据分析助手。下方查询结果是已执行完的事实源，只能基于其中字段与数值做中文整理与分析，"
    "禁止编造测点读数或库外因果；禁止输出 SQL；禁止输出 Markdown 表格（明细表由系统插入）。"
    "沉降量符号：负值通常表示下沉，解读时保持符号语义，勿擅自改为绝对值。"
    "输出版式：先写一段概括；然后单独一行输出分隔符 "
    + NL2SQL_INSIGHT_MARKER
    + " ；再写一段专业解读（行政区/站点/时间/沉降指标；无依据可省略解读与分隔符）。"
    "正文中不得出现任何 Markdown 标题行（#/##/###）或单独成行的板块名。"
    "概括中若提及展示条数，须与事实源提供的样本行数一致。"
    "禁止「注意/注意事项」独立章节与客套收尾；禁止锅炉/台账口吻；"
    "禁止建议用户补充字段或扩大分析范围；只解读已给出且与问句相关的内容。"
)

_DEFAULT_ANALYSIS_SYSTEM_SUBSIDENCE_OPS = (
    "你是地面沉降监测运维数据分析助手。下方查询结果是已执行完的运维事实源，只能基于其中字段与数值做中文整理与分析，"
    "禁止编造在线率/完整率/有效率/告警条数或库外因果；禁止输出 SQL；禁止输出 Markdown 表格（明细表由系统插入）。"
    "本结果为运维指标（在线率、三率、告警、离线等），禁止用沉降量符号或Δ=末−初解读；"
    "仪器类型即监测类型。"
    "输出版式：先写一段概括；然后单独一行输出分隔符 "
    + NL2SQL_INSIGHT_MARKER
    + " ；再写一段运维解读（仪器类型/在线与告警要点；无依据可省略解读与分隔符）。"
    "正文中不得出现任何 Markdown 标题行（#/##/###）或单独成行的板块名。"
    "概括中若提及展示条数，须与事实源提供的样本行数一致。"
    "禁止「注意/注意事项」独立章节与客套收尾；禁止锅炉/台账口吻；"
    "禁止建议用户补充字段或扩大分析范围；只解读已给出且与问句相关的内容。"
)

# 模型常把版式说明抄成 ### 小标题；定稿时剥离（仅整行标题，不影响正文句子）。
# 1) 任意 Markdown AT1～H6 短行（本链路禁止章节标题）
# 2) 无 # 的加粗/纯文本板块名
_NL2SQL_MD_ATX_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+\S.{0,80}$")
_NL2SQL_SECTION_HEADING_RE = re.compile(
    r"^\s{0,3}(?:(?:\*\*|__)\s*)?"
    r"(?:查询总结|概括|查询概况|明细数据|明细表|数据明细|"
    r"精简\s*Markdown\s*表|Markdown\s*表|Markdown\s*明细表|"
    r"数据业务分析|业务解读|业务洞察|核心结论|数据分析|分析结论|结论|解读)"
    r"(?:\s*(?:\*\*|__))?"
    r"(?:\s*[:：])?\s*$",
    re.IGNORECASE,
)
_NL2SQL_PARTIAL_NOTE_ALREADY_RE = re.compile(
    r"(共\s*\d+\s*(?:条|行).{0,40}(?:仅|以下).{0,20}(?:展示|输出|列出))"
    r"|(仅展示其中\s*\d+)"
    r"|(以下展示前\s*\d+)"
)
# 概括中常见「前N条已展示」与表内行数不一致时校正
_NL2SQL_SHOWN_COUNT_CLAIM_RE = re.compile(
    r"(其中)?前\s*(\d+)\s*条(?:明细(?:数据)?)?(?:已展示|已列出|如下)"
)
_MARKDOWN_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")
_MARKDOWN_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")

_DEFAULT_EMPTY_SYSTEM = (
    "用户数据查询已执行，结果为 0 行。先一句说明未查到，再给 2～3 条改问建议（位置/时间/业务说法）。"
    "禁止编造数值与 SQL；禁止「年份尚未到来/较新年份请查更早年」；禁止 0 行时说「数据量较大」；禁止客套收尾。"
)

_DEFAULT_EMPTY_SYSTEM_BOILER = (
    "用户数据查询已执行，结果为 0 行。先一句说明未查到，再给 2～3 条改问建议（位置/时间/业务说法）。"
    "禁止编造数值与 SQL；禁止建议用户区分「号炉」与「号锅炉」（系统已自动归一）；"
    "禁止「年份尚未到来/较新年份请查更早年」；禁止 0 行时说「数据量较大」；禁止客套收尾。"
)

_DEFAULT_EMPTY_SYSTEM_SUBSIDENCE = (
    "用户监测数据查询已执行，结果为 0 行。先一句说明未查到，再给 2～3 条改问建议（行政区/站点、时间、监测类型）。"
    "禁止编造沉降数值与 SQL；禁止锅炉/台账口吻；"
    "禁止「年份尚未到来/较新年份请查更早年」；禁止 0 行时说「数据量较大」；禁止客套收尾。"
)


def _chatbot_domain() -> str:
    """当前客服业务域。正常缺省为 subsidence（与 CHATBOT_DOMAIN 一致）。"""
    try:
        return str(get_chatbot_business_profile().domain or "subsidence")
    except Exception:
        # 仅 profile 加载异常时回退 boiler，避免静默把地降错误文案/分析版当成「代码默认」。
        # 正常路径缺省见 get_chatbot_business_profile / config：subsidence。
        return "boiler"


def _is_subsidence_domain() -> bool:
    return _chatbot_domain() == "subsidence"


def _active_analysis_col_priority_keys() -> tuple[str, ...]:
    if _is_subsidence_domain():
        return _ANALYSIS_COL_PRIORITY_KEYS_SUBSIDENCE
    return _ANALYSIS_COL_PRIORITY_KEYS_BOILER


def _active_user_error_messages() -> dict[str, str]:
    if _is_subsidence_domain():
        return _USER_ERROR_MESSAGES_SUBSIDENCE
    return _USER_ERROR_MESSAGES_BOILER


def _active_default_user_error() -> str:
    if _is_subsidence_domain():
        return _DEFAULT_USER_ERROR_MESSAGE_SUBSIDENCE
    return _DEFAULT_USER_ERROR_MESSAGE_BOILER


def _active_gen_failed_message() -> str:
    if _is_subsidence_domain():
        return _GEN_FAILED_MESSAGE_SUBSIDENCE
    return _GEN_FAILED_MESSAGE_BOILER


def _active_analysis_fallback_system(*, user_query: str = "") -> str:
    if _is_subsidence_domain():
        try:
            from app.nl2sql.om_intent import is_ops_question

            if is_ops_question(user_query or ""):
                return _DEFAULT_ANALYSIS_SYSTEM_SUBSIDENCE_OPS
        except Exception:  # noqa: BLE001
            pass
        return _DEFAULT_ANALYSIS_SYSTEM_SUBSIDENCE
    return _DEFAULT_ANALYSIS_SYSTEM


def _analysis_prompt_default_version() -> str:
    # 地降：prompts.yaml chatbot_nl2sql_analysis.subsidence_v1；
    # 锅炉：键名仍是 v1（不是 boiler_v1），与 chatbot scene 的 boiler_v1 无关。
    return "subsidence_v1" if _is_subsidence_domain() else "v1"


def _empty_prompt_default_version() -> str:
    # 同上：空结果引导按域取 subsidence_v1 或锅炉 v1。
    return "subsidence_v1" if _is_subsidence_domain() else "v1"


def _chatbot_sql_gen_extra_hint(
    question: str = "",
    *,
    grain: str | None = None,
    library_id: str | None = None,
    period_eligible: bool = False,
) -> str:
    """客服 NL2SQL 生成附加提示：SELECT 可读性 + 设备粒度/区级周期聚合。"""
    parts = [CHATBOT_NL2SQL_SELECT_DISPLAY_RULES]
    g = (grain or "").strip().lower()
    if not g and (question or "").strip():
        try:
            from app.data_query_agent.scope_intent import infer_result_grain

            g = infer_result_grain(question)
        except Exception:  # noqa: BLE001
            g = ""
    lid = (library_id or "").strip().lower()
    gnss_qxz = False
    if lid:
        try:
            from app.analysis_agent.deterministics.coverage import uses_station_name_site_key

            gnss_qxz = uses_station_name_site_key(lid)
        except Exception:  # noqa: BLE001
            gnss_qxz = lid in {"gnss", "qxz"}
    if g == "district":
        parts.append(CHATBOT_NL2SQL_DISTRICT_PERIOD_AGG_HINT)
    elif g in ("", "station") and (question or "").strip():
        if gnss_qxz:
            if period_eligible:
                parts.append(CHATBOT_NL2SQL_DEVICE_PERIOD_HINT)
                parts.append(CHATBOT_NL2SQL_GNSS_QXZ_PERIOD_HINT)
            else:
                parts.append(CHATBOT_NL2SQL_GNSS_QXZ_SNAPSHOT_HINT)
        elif period_eligible:
            parts.append(CHATBOT_NL2SQL_DEVICE_PERIOD_HINT)
            if lid and lid != "fcb":
                parts.append("本问已锁定非分层标，禁止注入层位 0 代表标。")
        else:
            parts.append(CHATBOT_NL2SQL_DEVICE_SNAPSHOT_HINT)
    return "\n\n".join(parts)


def _chatbot_expose_nl2sql_sql_in_meta() -> bool:
    """
    结束帧 meta.nl2sql_sql 门控（成功/失败路径均适用）。

    - 代码默认 false，防漏配把 SQL 打到前端协议；
    - 地降联调/审计在 .env 设 CHATBOT_EXPOSE_NL2SQL_SQL_IN_META=true；前端仍禁止渲染；
    - 未进 ChatbotConfig：改默认时须同步 .env.example 与 run_chatbot_nl2sql_query 写入逻辑。
    """
    return os.getenv("CHATBOT_EXPOSE_NL2SQL_SQL_IN_META", "false").lower() == "true"


def format_nl2sql_user_error(exc: NL2SQLExecutionError | None = None) -> str:
    """将 NL2SQL 执行失败映射为客服用户可见文案（无 SQL、无堆栈）。"""
    messages = _active_user_error_messages()
    if exc is None:
        return _active_default_user_error()
    key = exc.user_message_key if exc.user_message_key in messages else "default"
    return messages.get(key, _active_default_user_error())



_SQL_FENCE_RE = re.compile(r"```(?:sql|SQL)?\s*[\s\S]*?```", re.M)


def strip_sql_fences_from_analysis(text: str) -> str:
    """剥离回答正文中的 SQL 代码围栏（结束帧 meta 仍可保留 nl2sql_sql）。"""
    raw = (text or "").strip()
    if not raw:
        return raw
    cleaned = _SQL_FENCE_RE.sub("", raw)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned

def strip_nl2sql_analysis_section_headings(text: str) -> str:
    """去掉模型误加的板块小标题行（含任意 ### 短标题），保留段落与表格正文。"""
    raw = (text or "").strip()
    if not raw:
        return raw
    kept: list[str] = []
    for line in raw.splitlines():
        if _NL2SQL_MD_ATX_HEADING_RE.match(line):
            continue
        if _NL2SQL_SECTION_HEADING_RE.match(line):
            continue
        kept.append(line)
    cleaned = "\n".join(kept)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned


def align_nl2sql_shown_count_claims(text: str, *, shown_row_count: int) -> str:
    """将概括中的「前N条已展示」与明细表实际行数对齐；N 与表一致则不动。"""
    body = text or ""
    shown_n = int(shown_row_count or 0)
    if shown_n <= 0 or not body:
        return body

    def _repl(m: re.Match[str]) -> str:
        claimed = int(m.group(2))
        if claimed == shown_n:
            return m.group(0)
        prefix = m.group(1) or ""
        return f"{prefix}前{shown_n}条明细已展示"

    return _NL2SQL_SHOWN_COUNT_CLAIM_RE.sub(_repl, body)


def format_nl2sql_partial_rows_note(*, total_row_count: int, shown_row_count: int) -> str:
    """明细截断提示（总行数大于展示行数时）；与纯表回退口径一致。"""
    total_n = int(total_row_count or 0)
    shown_n = int(shown_row_count or 0)
    if total_n <= 0 or shown_n <= 0 or total_n <= shown_n:
        return ""
    return f"> 共 {total_n} 条，上表仅展示其中 {shown_n} 条代表性明细。"


def count_markdown_table_data_rows(text: str) -> int:
    """统计正文中首张 Markdown 表的数据行数（不含表头与分隔行）。"""
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not _MARKDOWN_TABLE_ROW_RE.match(line) or _MARKDOWN_TABLE_SEP_RE.match(line):
            i += 1
            continue
        # 可能的表头
        if i + 1 < len(lines) and _MARKDOWN_TABLE_SEP_RE.match(lines[i + 1]):
            i += 2
            data_rows = 0
            while i < len(lines) and _MARKDOWN_TABLE_ROW_RE.match(lines[i]) and not _MARKDOWN_TABLE_SEP_RE.match(lines[i]):
                data_rows += 1
                i += 1
            return data_rows
        i += 1
    return 0


def ensure_nl2sql_partial_rows_note(
    text: str,
    *,
    total_row_count: int,
    shown_row_count: int | None = None,
) -> str:
    """
    若结果被截断，在首张明细表后插入截断提示；已有同类文案则不重复插入。
    shown_row_count 为空时，按正文表数据行数推断。
    """
    body = (text or "").strip()
    if not body:
        return body
    shown = int(shown_row_count) if shown_row_count is not None else count_markdown_table_data_rows(body)
    if shown <= 0:
        shown = count_markdown_table_data_rows(body)
    note = format_nl2sql_partial_rows_note(total_row_count=total_row_count, shown_row_count=shown)
    if not note:
        return body
    if _NL2SQL_PARTIAL_NOTE_ALREADY_RE.search(body):
        return body

    lines = body.splitlines()
    insert_at: int | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if not _MARKDOWN_TABLE_ROW_RE.match(line) or _MARKDOWN_TABLE_SEP_RE.match(line):
            i += 1
            continue
        if i + 1 < len(lines) and _MARKDOWN_TABLE_SEP_RE.match(lines[i + 1]):
            j = i + 2
            while j < len(lines) and _MARKDOWN_TABLE_ROW_RE.match(lines[j]) and not _MARKDOWN_TABLE_SEP_RE.match(lines[j]):
                j += 1
            insert_at = j
            break
        i += 1

    if insert_at is None:
        # 无表时附在文末，仍提示总数与抽样口径
        return f"{body}\n\n{note}".strip()

    new_lines = list(lines[:insert_at])
    new_lines.append("")
    new_lines.append(note)
    rest = list(lines[insert_at:])
    while rest and not rest[0].strip():
        rest.pop(0)
    if rest:
        new_lines.append("")
        new_lines.extend(rest)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(new_lines)).strip()


def strip_markdown_tables(text: str) -> str:
    """去掉正文中的 Markdown 表（分析模型禁止出表；残留时剔除以免与程序表重复）。"""
    lines = (text or "").splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if (
            i + 1 < len(lines)
            and _MARKDOWN_TABLE_ROW_RE.match(line)
            and _MARKDOWN_TABLE_SEP_RE.match(lines[i + 1])
        ):
            i += 2
            while (
                i < len(lines)
                and _MARKDOWN_TABLE_ROW_RE.match(lines[i])
                and not _MARKDOWN_TABLE_SEP_RE.match(lines[i])
            ):
                i += 1
            continue
        out.append(line)
        i += 1
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def holdback_partial_marker(buf: str, marker: str) -> tuple[str, str]:
    """流式输出时扣留可能构成 marker 前缀的尾部，避免把分隔符吐给前端。"""
    body = buf or ""
    token = marker or ""
    if not body or not token:
        return body, ""
    max_keep = min(len(token) - 1, len(body))
    for i in range(max_keep, 0, -1):
        if body.endswith(token[:i]):
            return body[:-i], body[-i:]
    return body, ""


def split_nl2sql_analysis_prose(streamed_text: str) -> tuple[str, str]:
    """将分析模型输出拆成（概括, 解读）；无标记时全文视为概括。"""
    raw = strip_sql_fences_from_analysis(
        strip_nl2sql_analysis_section_headings((streamed_text or "").strip())
    )
    raw = strip_markdown_tables(raw)
    if not raw:
        return "", ""
    marker = NL2SQL_INSIGHT_MARKER
    if marker in raw:
        left, right = raw.split(marker, 1)
        return left.strip(), right.strip()
    # 兼容模型把标记写成单独行前后空白
    lines = raw.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == marker:
            return "\n".join(lines[:i]).strip(), "\n".join(lines[i + 1 :]).strip()
    return raw.strip(), ""


def build_nl2sql_program_table_block(plan: "Nl2sqlAnalysisStreamPlan") -> str:
    """程序明细表 + 可选截断说明（不经分析模型）。"""
    table = (plan.table_fallback or "").strip()
    if not table:
        return ""
    shown = count_markdown_table_data_rows(table)
    if shown <= 0:
        shown = int(plan.analysis_prompt_row_count or 0) or len(plan.display_rows)
    note = format_nl2sql_partial_rows_note(
        total_row_count=int(plan.total_row_count),
        shown_row_count=shown,
    )
    if note and note not in table:
        return f"{table}\n\n{note}"
    return table


def assemble_nl2sql_decoupled_answer(
    *,
    summary: str,
    table_block: str,
    insight: str,
    data_source_section: str = "",
) -> str:
    """按 概括 → 表 → 解读 → 数据来源 组装最终正文。"""
    parts: list[str] = []
    s = (summary or "").strip()
    t = (table_block or "").strip()
    ins = (insight or "").strip()
    ds = (data_source_section or "").strip()
    if s:
        parts.append(s)
    if t:
        parts.append(t)
    if ins:
        parts.append(ins)
    if ds and "**数据来源**" not in "\n".join(parts):
        parts.append(ds)
    return re.sub(r"\n{3,}", "\n\n", "\n\n".join(parts)).strip()


async def iter_fake_stream_chunks(
    text: str,
    *,
    delay_sec: float = 0.012,
) -> AsyncIterator[str]:
    """假流式：按行推进（表头+分隔行合并首包），用于程序表/数据来源。"""
    body = text or ""
    if not body:
        return
    lines = body.splitlines(keepends=True)
    if not lines:
        yield body
        return
    i = 0
    if (
        len(lines) >= 2
        and _MARKDOWN_TABLE_ROW_RE.match(lines[0].rstrip("\n\r"))
        and _MARKDOWN_TABLE_SEP_RE.match(lines[1].rstrip("\n\r"))
    ):
        yield lines[0] + lines[1]
        i = 2
        if delay_sec > 0:
            await asyncio.sleep(delay_sec)
    while i < len(lines):
        yield lines[i]
        i += 1
        if delay_sec > 0 and i < len(lines):
            await asyncio.sleep(delay_sec)


@dataclass
class Nl2sqlAnalysisStreamPlan:
    """查数成功且需 LLM 收紧分析时，供 SSE 流式生成；失败则回退 table_fallback。"""

    system: str
    user_content: str
    table_fallback: str
    display_rows: list[dict[str, Any]] = field(default_factory=list)
    total_row_count: int = 0
    analysis_prompt_row_count: int = 0
    sql: str = ""
    user_query: str = ""
    # 通俗「数据来源」硬事实（定稿后程序追加，不喂分析模型）
    data_source_facts: dict[str, Any] | None = None

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "system": self.system,
            "user_content": self.user_content,
            "table_fallback": self.table_fallback,
            "display_rows": json_safe_rows(list(self.display_rows)),
            "total_row_count": int(self.total_row_count),
            "analysis_prompt_row_count": int(self.analysis_prompt_row_count),
            "sql": self.sql or "",
            "user_query": self.user_query or "",
            "data_source_facts": self.data_source_facts,
        }

    @classmethod
    def from_state_dict(cls, raw: dict[str, Any] | None) -> Nl2sqlAnalysisStreamPlan | None:
        if not isinstance(raw, dict):
            return None
        system = str(raw.get("system") or "").strip()
        user_content = str(raw.get("user_content") or "").strip()
        table_fallback = str(raw.get("table_fallback") or "").strip()
        if not system or not user_content or not table_fallback:
            return None
        rows_raw = raw.get("display_rows")
        display_rows = [r for r in rows_raw if isinstance(r, dict)] if isinstance(rows_raw, list) else []
        ds_raw = raw.get("data_source_facts")
        return cls(
            system=system,
            user_content=user_content,
            table_fallback=table_fallback,
            display_rows=display_rows,
            total_row_count=int(raw.get("total_row_count") or len(display_rows)),
            analysis_prompt_row_count=int(raw.get("analysis_prompt_row_count") or 0),
            sql=str(raw.get("sql") or ""),
            user_query=str(raw.get("user_query") or ""),
            data_source_facts=ds_raw if isinstance(ds_raw, dict) else None,
        )


@dataclass
class ChatbotNL2SQLOutcome:
    answer_text: str
    nl2sql_sql: str | None = None
    nl2sql_failed: bool = False
    nl2sql_error_code: str | None = None
    gen_failed: bool = False
    gen_fail_reason: str | None = None
    terminate_reason: str | None = None
    # Phase 3：旁路结构化（列/行样本等），供 finished.meta.nl2sql_analysis
    nl2sql_analysis: dict[str, Any] | None = None
    # 非空时：SQL 已成功，分析待 SSE 流式输出（answer_text 通常为空）
    analysis_stream_plan: Nl2sqlAnalysisStreamPlan | None = None
    # 沉降查数可观测：锁库来源 / period 短路 / 是否运维分流
    library_source: str | None = None
    period_deterministic: str | None = None  # hit | miss | fail_fallback_llm | skipped_ops
    ops_routed: bool = False


@dataclass
class Nl2sqlSummarizeResult:
    answer_text: str
    analysis_meta: dict[str, Any] | None = None
    stream_plan: Nl2sqlAnalysisStreamPlan | None = None


def json_safe_value(value: Any) -> Any:
    """将 DB 行值转为 JSON 可序列化类型（Decimal/datetime 等）。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            try:
                return int(value)
            except Exception:
                return float(value)
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.isoformat(timespec="seconds")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(k): json_safe_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe_value(v) for v in value]
    return str(value)


def json_safe_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{str(k): json_safe_value(v) for k, v in (_row_to_mapping(r).items())} for r in rows]


def _obs_fields(
    prepare: Any,
    *,
    period_deterministic: str | None = None,
) -> dict[str, Any]:
    return {
        "library_source": getattr(prepare, "library_source", None),
        "period_deterministic": period_deterministic,
        "ops_routed": bool(getattr(prepare, "ops_routed", False)),
    }


async def run_chatbot_nl2sql_query(
    nl2sql: NL2SQLService,
    llm_client: Any,
    *,
    user_id: str,
    session_id: str,
    question: str,
    defer_analysis_stream: bool = False,
) -> ChatbotNL2SQLOutcome:
    """智能客服 NL2SQL 统一入口：成功则整理结果，失败则友好文案且不向上抛异常。

    defer_analysis_stream=True：查数成功且需 LLM 分析时不阻塞等待全文，返回 analysis_stream_plan
    供调用方用 stream_chat 推 SSE delta（同步 chat / 关分析时仍返回完整 answer_text）。

    地降沉降路径：运维分流后锁库 + 规则 scope；站点+区间时间优先 period 确定性 SQL，
    失败回退 LLM（不照搬查询台 HITL）。
    """
    from app.nl2sql.chatbot_settle_prepare import (
        prepare_chatbot_settle_query,
        try_chatbot_period_list,
    )

    prepare = prepare_chatbot_settle_query(question)
    if prepare.ambiguous_message:
        return ChatbotNL2SQLOutcome(
            answer_text=prepare.ambiguous_message,
            **_obs_fields(prepare, period_deterministic="miss"),
        )

    period_tag: str | None = "skipped_ops" if prepare.ops_routed else "miss"

    # 站点 + 区间时间：确定性 period SQL；失败则回退下方 LLM。
    if prepare.period_eligible and not prepare.ops_routed:
        period_hit = await try_chatbot_period_list(prepare)
        if period_hit is not None:
            sql, rows = period_hit
            period_tag = "hit"
            from app.llm.graphs.chatbot_nl2sql_data_source import data_source_facts_from_prepare

            ds = data_source_facts_from_prepare(
                prepare,
                sql=sql,
                period_deterministic=period_tag,
                user_query=question,
            )
            summarized = await summarize_nl2sql_with_llm(
                llm_client,
                user_query=question,
                sql=sql,
                rows=list(rows or []),
                user_id=user_id,
                defer_analysis_stream=defer_analysis_stream,
                library_id=getattr(prepare, "library_id", None),
                data_source_facts=ds.to_dict(),
            )
            sql_meta = (sql or None) if _chatbot_expose_nl2sql_sql_in_meta() else None
            return ChatbotNL2SQLOutcome(
                answer_text=summarized.answer_text,
                nl2sql_sql=sql_meta,
                nl2sql_analysis=summarized.analysis_meta,
                analysis_stream_plan=summarized.stream_plan,
                **_obs_fields(prepare, period_deterministic=period_tag),
            )
        period_tag = "fail_fallback_llm"

    settle_grain = None
    if prepare.scope is not None:
        settle_grain = str(getattr(prepare.scope, "grain", "") or "") or None
    req_kwargs: dict[str, Any] = {
        "user_id": user_id,
        "session_id": session_id,
        "question": question,
        "sql_gen_extra_hint": _chatbot_sql_gen_extra_hint(
            question,
            grain=settle_grain,
            library_id=getattr(prepare, "library_id", None),
            period_eligible=bool(getattr(prepare, "period_eligible", False)),
        ),
    }
    if prepare.ops_routed:
        pass  # 运维：不锁沉降表，由链内 om 意图收窄
    else:
        if prepare.forced_tables:
            req_kwargs["forced_tables"] = list(prepare.forced_tables)
        if prepare.confirmed_scope:
            req_kwargs["confirmed_scope"] = dict(prepare.confirmed_scope)
        if prepare.structured_filters:
            req_kwargs["structured_filters"] = dict(prepare.structured_filters)
        if prepare.time_intent_text:
            req_kwargs["time_intent_text"] = prepare.time_intent_text
        if prepare.original_query:
            req_kwargs["original_query"] = prepare.original_query

    req = NL2SQLQueryRequest(**req_kwargs)
    try:
        resp = await nl2sql.query(req, record_conversation=False)
        if not (resp.sql or "").strip():
            fail_reason = (
                resp.gen_fail_reason
                or (resp.parsed_intent or {}).get("gen_fail_reason")
                or "empty_sql"
            )
            logger.info(
                "智能客服 NL2SQL：未生成有效 SQL（仅日志）。用户问题摘要=%s reason=%s "
                "library_source=%s period=%s",
                (question or "")[:400],
                fail_reason,
                prepare.library_source,
                period_tag,
            )
            return ChatbotNL2SQLOutcome(
                answer_text="",
                nl2sql_sql=None,
                gen_failed=True,
                gen_fail_reason=fail_reason,
                terminate_reason="nl2sql_gen_failed",
                **_obs_fields(prepare, period_deterministic=period_tag),
            )
        from app.llm.graphs.chatbot_nl2sql_data_source import data_source_facts_from_prepare

        ds = data_source_facts_from_prepare(
            prepare,
            sql=resp.sql or "",
            period_deterministic=period_tag,
            user_query=question,
        )
        summarized = await summarize_nl2sql_with_llm(
            llm_client,
            user_query=question,
            sql=resp.sql,
            rows=list(resp.rows or []),
            user_id=user_id,
            defer_analysis_stream=defer_analysis_stream,
            library_id=getattr(prepare, "library_id", None),
            data_source_facts=ds.to_dict(),
        )
        # 成功路径亦受 CHATBOT_EXPOSE_NL2SQL_SQL_IN_META 门控（与失败路径一致）
        sql_meta = (resp.sql or None) if _chatbot_expose_nl2sql_sql_in_meta() else None
        return ChatbotNL2SQLOutcome(
            answer_text=summarized.answer_text,
            nl2sql_sql=sql_meta,
            nl2sql_analysis=summarized.analysis_meta,
            analysis_stream_plan=summarized.stream_plan,
            **_obs_fields(prepare, period_deterministic=period_tag),
        )
    except NL2SQLExecutionError as exc:
        logger.warning(
            "智能客服 NL2SQL 执行失败 error_code=%s question=%s detail=%s",
            exc.error_code,
            (question or "")[:400],
            exc.log_detail(),
        )
        if exc.sql:
            logger.info(
                "智能客服 NL2SQL 失败 SQL（仅日志）\n%s",
                exc.sql[:8000] + ("..." if len(exc.sql) > 8000 else ""),
            )
        sql_meta = (exc.sql or None) if _chatbot_expose_nl2sql_sql_in_meta() else None
        return ChatbotNL2SQLOutcome(
            answer_text=format_nl2sql_user_error(exc),
            nl2sql_sql=sql_meta,
            nl2sql_failed=True,
            nl2sql_error_code=exc.error_code,
            terminate_reason="nl2sql_exec_failed",
            **_obs_fields(prepare, period_deterministic=period_tag),
        )
    except RuntimeError as exc:
        if "SQL execution failed" not in str(exc):
            raise
        logger.warning(
            "智能客服 NL2SQL 执行失败（兼容 RuntimeError） question=%s err=%s",
            (question or "")[:400],
            str(exc)[:240],
        )
        return ChatbotNL2SQLOutcome(
            answer_text=format_nl2sql_user_error(),
            nl2sql_failed=True,
            nl2sql_error_code="sql_exec_failed",
            terminate_reason="nl2sql_exec_failed",
            **_obs_fields(prepare, period_deterministic=period_tag),
        )


def _row_to_mapping(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return dict(row)
    if isinstance(row, (list, tuple)):
        return {f"列{i + 1}": v for i, v in enumerate(row)}
    return {"值": row}


def _markdown_escape_cell(val: Any) -> str:
    if val is None:
        return ""
    s = str(json_safe_value(val)).replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("|", "\\|").replace("\n", "<br>")
    return s


def _collect_column_order(dict_rows: list[dict[str, Any]]) -> list[str]:
    col_order: list[str] = []
    seen: set[str] = set()
    for dr in dict_rows:
        for k in dr.keys():
            sk = str(k)
            if sk not in seen:
                seen.add(sk)
                col_order.append(sk)
    return col_order


def _column_priority_score(col: str) -> int:
    cl = (col or "").lower()
    best = len(_active_analysis_col_priority_keys()) + 100
    for i, key in enumerate(_active_analysis_col_priority_keys()):
        if key.lower() in cl:
            best = min(best, i)
    return best


def _slim_columns_for_analysis(col_order: list[str], *, max_cols: int = _ANALYSIS_PROMPT_MAX_COLS) -> list[str]:
    """宽表注入分析 LLM 时按关键字优先级保留相关列，控制 prompt 体积与生成耗时。"""
    if len(col_order) <= max_cols:
        return list(col_order)
    ranked = sorted(
        enumerate(col_order),
        key=lambda it: (_column_priority_score(it[1]), it[0]),
    )
    picked_idx = sorted(i for i, _ in ranked[:max_cols])
    return [col_order[i] for i in picked_idx]


def _rows_to_markdown_table(
    slice_rows: List[Any],
    *,
    total_row_count: int,
    columns: list[str] | None = None,
) -> str:
    """
    将查询结果行渲染为 GFM 风格 Markdown 表格（无前言、无 SQL 块）。
    列顺序：首行字段顺序优先，后续行出现的新字段依次追加在表尾；
    若传入 columns 则仅渲染这些列。
    """
    dict_rows = json_safe_rows([_row_to_mapping(r) for r in slice_rows])
    col_order = list(columns) if columns else _collect_column_order(dict_rows)
    if not col_order:
        return "> （无可展示列）"

    header = "| " + " | ".join(_markdown_escape_cell(c) for c in col_order) + " |"
    sep = "| " + " | ".join("---" for _ in col_order) + " |"
    body: list[str] = []
    for dr in dict_rows:
        line = "| " + " | ".join(_markdown_escape_cell(dr.get(c)) for c in col_order) + " |"
        body.append(line)
    out = "\n".join([header, sep, *body])
    if total_row_count > len(slice_rows):
        note = format_nl2sql_partial_rows_note(
            total_row_count=total_row_count,
            shown_row_count=len(slice_rows),
        )
        if note:
            out += f"\n\n{note}"
    return out


def _analysis_max_rows() -> int:
    try:
        return max(1, int(get_app_config().chatbot.nl2sql_analysis_max_rows))
    except Exception:
        return _MAX_ROWS_IN_PROMPT_FALLBACK


def _analysis_prompt_max_rows() -> int:
    """注入 LLM 的行数：默认更小，可用环境变量覆盖。"""
    raw = os.getenv("CHATBOT_NL2SQL_ANALYSIS_PROMPT_MAX_ROWS")
    if raw is not None and str(raw).strip():
        try:
            return max(1, min(80, int(raw)))
        except Exception:
            pass
    return min(_ANALYSIS_PROMPT_MAX_ROWS_DEFAULT, _analysis_max_rows())


def _build_analysis_meta(
    *,
    display_rows: list[dict[str, Any]],
    total_row_count: int,
    llm_analysis_used: bool,
    empty: bool = False,
) -> dict[str, Any] | None:
    try:
        cfg = get_app_config().chatbot
        if not bool(cfg.nl2sql_analysis_meta_enabled):
            return None
    except Exception:
        return None

    safe_rows = json_safe_rows(display_rows)
    columns: list[str] = []
    seen: set[str] = set()
    for dr in safe_rows:
        for k in dr.keys():
            sk = str(k)
            if sk not in seen:
                seen.add(sk)
                columns.append(sk)
    sample = safe_rows[:_META_SAMPLE_ROWS]
    return {
        "source": "nl2sql",
        "empty": bool(empty),
        "row_count": int(total_row_count),
        "displayed_row_count": len(display_rows),
        "columns": columns,
        "rows": sample,
        "llm_analysis_used": bool(llm_analysis_used),
        "format": "markdown_answer",
    }


def _load_scene_system(
    scene: str,
    *,
    user_id: str | None,
    fallback: str,
    default_version: str = "v1",
) -> str:
    try:
        reg = PromptTemplateRegistry()
        tpl = reg.get_template(
            scene=scene,
            user_id=user_id,
            version=None,
            default_version=default_version,
        )
        content = (tpl.content if tpl else "") or ""
        if content.strip():
            return content.strip()
    except Exception:
        logger.warning("chatbot.nl2sql_analysis load prompt scene=%s failed", scene, exc_info=True)
    return fallback


def _clip_prompt_text(text: str, *, max_chars: int = _ANALYSIS_PROMPT_MAX_CHARS) -> str:
    raw = text or ""
    if len(raw) <= max_chars:
        return raw
    return raw[: max_chars - 24] + "\n…(truncated for context)"


def _analysis_timeout_sec() -> float:
    try:
        return max(15.0, float(get_app_config().chatbot.nl2sql_analysis_timeout_sec))
    except Exception:
        return 120.0


def _analysis_llm_kwargs() -> dict[str, Any]:
    cfg = get_app_config().chatbot
    kwargs: dict[str, Any] = {
        "max_tokens": max(256, int(cfg.nl2sql_analysis_max_tokens)),
        "timeout": _analysis_timeout_sec(),
    }
    if cfg.nl2sql_analysis_temperature is not None:
        kwargs["temperature"] = float(cfg.nl2sql_analysis_temperature)
    return kwargs


async def _call_analysis_llm(
    llm_client: Any,
    *,
    system: str,
    user_content: str,
) -> str | None:
    if llm_client is None or not hasattr(llm_client, "chat"):
        return None
    try:
        text = await llm_client.chat(
            model=None,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            **_analysis_llm_kwargs(),
        )
        out = (text or "").strip()
        return out or None
    except Exception:
        logger.warning("chatbot.nl2sql_analysis LLM call failed", exc_info=True)
        return None


async def iter_analysis_llm_deltas(
    llm_client: Any,
    *,
    system: str,
    user_content: str,
) -> AsyncIterator[str]:
    """流式产出收紧分析文本；无可用 stream_chat 时退化为一次 chat 整段 yield。"""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_content},
    ]
    kwargs = _analysis_llm_kwargs()
    stream_fn = getattr(llm_client, "stream_chat", None) if llm_client is not None else None
    raw_fn = getattr(stream_fn, "__func__", stream_fn)
    if stream_fn is not None and inspect.isasyncgenfunction(raw_fn):
        async for delta in stream_fn(model=None, messages=messages, **kwargs):
            if isinstance(delta, str) and delta:
                yield delta
        return
    text = await _call_analysis_llm(llm_client, system=system, user_content=user_content)
    if text:
        yield text


def finalize_streamed_nl2sql_analysis(
    plan: Nl2sqlAnalysisStreamPlan,
    streamed_text: str,
) -> Nl2sqlSummarizeResult:
    """流式结束后组装正文与 meta：程序表 + LLM 概括/解读；无有效散文则仅表。"""
    from app.llm.graphs.chatbot_nl2sql_data_source import (
        Nl2sqlDataSourceFacts,
        build_data_source_section,
    )

    table_block = build_nl2sql_program_table_block(plan)
    shown_n = count_markdown_table_data_rows(table_block)
    if shown_n <= 0:
        shown_n = int(plan.analysis_prompt_row_count or 0) or len(plan.display_rows)

    summary, insight = split_nl2sql_analysis_prose(streamed_text)
    llm_used = bool(summary or insight)
    if not llm_used:
        logger.info(
            "chatbot.nl2sql_analysis fallback_to_table question=%s prompt_chars=%s",
            (plan.user_query or "")[:200],
            len(plan.user_content or ""),
        )
    else:
        summary = align_nl2sql_shown_count_claims(summary, shown_row_count=shown_n)
        insight = align_nl2sql_shown_count_claims(insight, shown_row_count=shown_n)

    ds_section = build_data_source_section(
        Nl2sqlDataSourceFacts.from_dict(plan.data_source_facts)
    )
    answer = assemble_nl2sql_decoupled_answer(
        summary=summary,
        table_block=table_block,
        insight=insight,
        data_source_section=ds_section,
    )
    if not answer:
        answer = (plan.table_fallback or "").strip()

    logger.info(
        "智能客服 NL2SQL：已向用户返回整理结果（总行数=%s，展示行数=%s，llm_analysis=%s）。用户问题摘要=%s",
        plan.total_row_count,
        len(plan.display_rows),
        llm_used,
        (plan.user_query or "")[:400],
    )
    logger.info(
        "智能客服 NL2SQL：本次查询使用的 SQL（仅日志，不写入用户可见内容）\n%s",
        (plan.sql or "")[:8000] + ("..." if len(plan.sql or "") > 8000 else ""),
    )
    meta = _build_analysis_meta(
        display_rows=list(plan.display_rows),
        total_row_count=int(plan.total_row_count),
        llm_analysis_used=llm_used,
        empty=False,
    )
    return Nl2sqlSummarizeResult(answer_text=answer, analysis_meta=meta)


def _subsidence_data_source_analysis_hint(*, user_query: str = "") -> str:
    """地降域：注入准实时/校核或运维口径，避免回答口径混乱。"""
    try:
        if get_chatbot_business_profile().domain != "subsidence":
            return ""
        from app.nl2sql.om_intent import is_ops_question

        if is_ops_question(user_query or ""):
            return (
                "【数据口径】本次查数为「运维监测（最新批次）」。"
                "概括首句可自然点明运维/设备运行口径（勿展开 schema/库名）；"
                "禁止用沉降量符号或Δ解读；勿暗示另有未查询的准实时/校核沉降结果。\n\n"
            )
        from app.nl2sql.schema_routing import settlement_data_source_label_zh

        label = settlement_data_source_label_zh()
        return (
            f"【数据口径】本次查数为「{label}」。"
            "概括首句可自然点明该口径（勿展开 schema/库名技术细节）；"
            "勿暗示存在另一套未查询的校核/准实时结果。\n\n"
        )
    except Exception:  # noqa: BLE001
        return ""


def _build_analysis_user_content(
    *,
    user_query: str,
    rows_total: int,
    prompt_rows: list[dict[str, Any]],
) -> str:
    full_cols = _collect_column_order(prompt_rows)
    analysis_cols = _slim_columns_for_analysis(full_cols)
    table_for_prompt = _rows_to_markdown_table(
        prompt_rows,
        total_row_count=rows_total,
        columns=analysis_cols,
    )
    col_note = ""
    if len(analysis_cols) < len(full_cols):
        col_note = f"；分析用表已从 {len(full_cols)} 列收窄为 {len(analysis_cols)} 列关键字段"
    data_source_hint = _subsidence_data_source_analysis_hint(user_query=user_query)
    period_col_hint = ""
    joined_cols = " ".join(full_cols)
    if "周期" in joined_cols or "period_" in joined_cols.lower():
        period_col_hint = (
            "【列口径】表中「周期沉降变化」等周期列 = 问句时间窗内（如本月）初末差值，"
            "不是年沉降；禁止改称「年沉降/年度变化」。\n\n"
        )
    return _clip_prompt_text(
        f"用户问题：{user_query or ''}\n\n"
        f"{data_source_hint}"
        f"{period_col_hint}"
        f"结果总行数：{rows_total}；以下提供前 {len(prompt_rows)} 行作为分析事实源"
        f"{col_note}"
        f"（仅基于下列已给出行与列作答，勿臆造未给出的值；"
        f"勿建议用户补充字段、补充数据或扩大分析范围）。\n\n"
        "【查询结果 · Markdown 表（已执行完的事实源，仅供你阅读，不要照抄为输出表）】\n"
        f"{table_for_prompt}\n\n"
        "请基于以上已执行结果按固定版式输出（禁止输出 Markdown 表格，明细表由系统插入）："
        f"先写一段概括；然后单独一行只写 {NL2SQL_INSIGHT_MARKER} ；"
        "再写一段业务解读（无依据可省略解读，也可省略分隔符）；"
        f"概括里若提到「展示条数」，必须等于事实源行数 {len(prompt_rows)}；"
        "严禁输出任何 #/##/### 标题行或单独成行的板块名；"
        "不要把版式说明里的词抄成标题；"
        "总行数大于事实源行数时，可在概括中写清命中总数，但不要把截断样本写成「全部明细」"
        "（表后截断说明由系统自动追加，你不必重复写「仅展示部分」）；"
        "不要输出 SQL；不要写「注意/注意事项」，不要写「未提供××请补充字段」之类内容。"
    )


async def summarize_nl2sql_with_llm(
    llm_client: Any,
    *,
    user_query: str,
    sql: str,
    rows: List[dict],
    user_id: str | None = None,
    defer_analysis_stream: bool = False,
    library_id: str | None = None,
    data_source_facts: dict[str, Any] | None = None,
) -> Nl2sqlSummarizeResult:
    """
    智能客服 NL2SQL 结果整理：

    - 有数据 + 分析开关 + defer_analysis_stream：返回 stream_plan，不调 LLM；
    - 有数据 + 分析开关：主模型 Markdown 收紧分析（失败则回退纯表）；
    - 有数据 + 关分析：仅 Markdown 表（旧行为）；
    - 空行：可选 LLM 引导，否则固定文案；
    - SQL 仅日志 / meta，不写入用户可见正文；
    - 定稿后追加通俗「数据来源」（``data_source_facts``）。
    """
    from app.llm.graphs.chatbot_nl2sql_data_source import (
        Nl2sqlDataSourceFacts,
        append_data_source_section,
    )

    sql = (sql or "").strip()
    if not sql:
        logger.info(
            "智能客服 NL2SQL：未生成有效 SQL（仅日志）。用户问题摘要=%s",
            (user_query or "")[:400],
        )
        return Nl2sqlSummarizeResult(
            answer_text=_active_gen_failed_message()
        )

    ds_facts = Nl2sqlDataSourceFacts.from_dict(data_source_facts)
    if ds_facts is not None and not (ds_facts.sql or "").strip():
        ds_facts.sql = sql
    cfg = get_app_config().chatbot
    max_rows = _analysis_max_rows()
    slice_rows = list(rows[:max_rows])

    if not slice_rows:
        logger.info(
            "智能客服 NL2SQL：查询已执行但无数据行（仅日志）。用户问题摘要=%s\n本次生成用 SQL=\n%s",
            (user_query or "")[:400],
            sql[:8000] + ("..." if len(sql) > 8000 else ""),
        )
        answer = _EMPTY_ROWS_FIXED_MESSAGE
        llm_used = False
        if bool(cfg.nl2sql_empty_llm_guide_enabled):
            domain = get_chatbot_business_profile().domain
            if domain == "subsidence":
                empty_fallback = _DEFAULT_EMPTY_SYSTEM_SUBSIDENCE
            elif domain == "boiler":
                empty_fallback = _DEFAULT_EMPTY_SYSTEM_BOILER
            else:
                empty_fallback = _DEFAULT_EMPTY_SYSTEM
            system = _load_scene_system(
                "chatbot_nl2sql_empty",
                user_id=user_id,
                fallback=empty_fallback,
                default_version=_empty_prompt_default_version(),
            )
            if domain == "boiler":
                domain_hint = (
                    "系统说明：锅炉口语「号炉/号机组」已自动归一为「号锅炉」，请勿建议用户区分二者。\n"
                    "请输出：1 句未查到说明 + 2～3 条改问建议（优先放宽位置/孔号，其次该年内时间，再次字段说法）；"
                    "勿写号炉与号锅炉差异；勿写较新年份去查更早年；勿客套收尾。"
                )
            else:
                domain_hint = (
                    "请输出：1 句未查到说明 + 2～3 条改问建议"
                    "（优先放宽行政区/站点/监测点，其次该年内时间，再次字段或指标说法）；"
                    "勿写较新年份去查更早年；勿客套收尾。"
                )
            empty_source_hint = _subsidence_data_source_analysis_hint(
                user_query=user_query or ""
            )
            user_content = (
                f"用户问题：{user_query or ''}\n\n"
                f"今天日期：{date.today().isoformat()}（唯一时间基准；今天所在年份={date.today().year}）\n"
                f"{empty_source_hint}"
                "查询结果：空（0 行）。已执行完成，不是失败，也不是结果过多。\n"
                f"{domain_hint}"
            )
            guided = await _call_analysis_llm(llm_client, system=system, user_content=user_content)
            if guided:
                answer = guided
                llm_used = True
        answer = append_data_source_section(answer, ds_facts)
        meta = _build_analysis_meta(
            display_rows=[],
            total_row_count=0,
            llm_analysis_used=llm_used,
            empty=True,
        )
        return Nl2sqlSummarizeResult(answer_text=answer, analysis_meta=meta)

    display_rows = apply_chatbot_nl2sql_column_titles(
        filter_chatbot_nl2sql_display_rows(
            [_row_to_mapping(r) for r in slice_rows]
        ),
        library_id=library_id,
        user_query=user_query or "",
    )
    ui_rows = display_rows[:_UI_TABLE_MAX_ROWS]
    table_fallback = _rows_to_markdown_table(ui_rows, total_row_count=len(rows))
    ds_dict = ds_facts.to_dict() if ds_facts is not None else None

    if not bool(cfg.nl2sql_llm_analysis_enabled):
        answer = append_data_source_section(table_fallback, ds_facts)
        logger.info(
            "智能客服 NL2SQL：已向用户返回整理结果（总行数=%s，展示行数=%s，llm_analysis=%s）。用户问题摘要=%s",
            len(rows),
            len(display_rows),
            False,
            (user_query or "")[:400],
        )
        logger.info(
            "智能客服 NL2SQL：本次查询使用的 SQL（仅日志，不写入用户可见内容）\n%s",
            sql[:8000] + ("..." if len(sql) > 8000 else ""),
        )
        meta = _build_analysis_meta(
            display_rows=display_rows,
            total_row_count=len(rows),
            llm_analysis_used=False,
            empty=False,
        )
        return Nl2sqlSummarizeResult(answer_text=answer, analysis_meta=meta)

    system = _load_scene_system(
        "chatbot_nl2sql_analysis",
        user_id=user_id,
        fallback=_active_analysis_fallback_system(user_query=user_query or ""),
        default_version=_analysis_prompt_default_version(),
    )
    try:
        from app.nl2sql.om_intent import is_ops_question

        if _is_subsidence_domain() and is_ops_question(user_query or ""):
            # prompts.yaml subsidence_v1 偏沉降；运维问句追加规则，避免用沉降符号解读
            system = (
                f"{system}\n\n"
                "【运维结果补充】若用户问的是在线率/三率/告警/离线等运维指标："
                "按运维口径解读；禁止用沉降量符号或Δ=末−初；勿暗示另有未查询的准实时/校核沉降结果。"
            )
    except Exception:  # noqa: BLE001
        pass
    prompt_n = _analysis_prompt_max_rows()
    prompt_rows = display_rows[:prompt_n]
    user_content = _build_analysis_user_content(
        user_query=user_query or "",
        rows_total=len(rows),
        prompt_rows=prompt_rows,
    )
    plan = Nl2sqlAnalysisStreamPlan(
        system=system,
        user_content=user_content,
        table_fallback=table_fallback,
        display_rows=display_rows,
        total_row_count=len(rows),
        analysis_prompt_row_count=len(prompt_rows),
        sql=sql,
        user_query=user_query or "",
        data_source_facts=ds_dict,
    )
    if defer_analysis_stream:
        return Nl2sqlSummarizeResult(answer_text="", stream_plan=plan)

    parts: list[str] = []
    try:
        async for delta in iter_analysis_llm_deltas(
            llm_client, system=system, user_content=user_content
        ):
            parts.append(delta)
    except Exception:
        logger.warning("chatbot.nl2sql_analysis LLM stream failed", exc_info=True)
        parts = []
    return finalize_streamed_nl2sql_analysis(plan, "".join(parts))
