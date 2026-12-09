"""chatbot_nl2sql_answer 单元测试。"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.llm.graphs.chatbot_nl2sql_answer import (
    format_nl2sql_user_error,
    run_chatbot_nl2sql_query,
    summarize_nl2sql_with_llm,
)
from app.models.nl2sql import NL2SQLQueryResponse
from app.nl2sql.errors import NL2SQLExecutionError


def _cfg(**overrides):
    base = {
        "nl2sql_llm_analysis_enabled": False,
        "nl2sql_empty_llm_guide_enabled": False,
        "nl2sql_analysis_max_rows": 80,
        "nl2sql_analysis_max_tokens": 1024,
        "nl2sql_analysis_timeout_sec": 120.0,
        "nl2sql_analysis_temperature": 0.2,
        "nl2sql_analysis_meta_enabled": True,
    }
    base.update(overrides)
    return type("C", (), base)()


@pytest.mark.asyncio
async def test_summarize_empty_rows_omits_sql_from_user_text():
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type("A", (), {"chatbot": _cfg()})()
        result = await summarize_nl2sql_with_llm(
            None,
            user_query="换管统计",
            sql="SELECT 1",
            rows=[],
        )
    text = result.answer_text
    assert "查询已执行，当前条件下没有返回数据行" in text
    assert "```sql" not in text
    assert "SELECT 1" not in text
    assert result.analysis_meta is not None
    assert result.analysis_meta.get("empty") is True


@pytest.mark.asyncio
async def test_summarize_with_rows_omits_sql_from_user_text():
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type("A", (), {"chatbot": _cfg()})()
        result = await summarize_nl2sql_with_llm(
            None,
            user_query="换管统计",
            sql="SELECT 1",
            rows=[{"名称": "A"}],
        )
    text = result.answer_text
    assert "|" in text
    assert "```sql" not in text
    assert "SELECT 1" not in text
    assert result.analysis_meta is not None
    assert result.analysis_meta.get("llm_analysis_used") is False
    assert "名称" in (result.analysis_meta.get("columns") or [])


@pytest.mark.asyncio
async def test_summarize_with_llm_analysis_uses_model_markdown():
    llm = MagicMock()
    llm.chat = AsyncMock(
        return_value=(
            "### 查询总结\n"
            "负荷正常。\n\n"
            "### 明细数据\n"
            "| 锅炉 | 负荷 |\n| --- | --- |\n| 1号 | 100 |\n\n"
            "### 数据业务分析\n"
            "请关注负荷波动。"
        )
    )
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type(
            "A",
            (),
            {"chatbot": _cfg(nl2sql_llm_analysis_enabled=True)},
        )()
        with patch(
            "app.llm.graphs.chatbot_nl2sql_answer._load_scene_system",
            return_value="sys",
        ):
            result = await summarize_nl2sql_with_llm(
                llm,
                user_query="本厂1号锅炉当前负荷是多少",
                sql="SELECT load FROM t",
                rows=[{"锅炉": "1号", "负荷": 100}],
            )
    assert "负荷正常" in result.answer_text
    assert "请关注负荷波动" in result.answer_text
    assert "### 查询总结" not in result.answer_text
    assert "### 明细数据" not in result.answer_text
    assert "### 数据业务分析" not in result.answer_text
    assert result.analysis_meta is not None
    assert result.analysis_meta.get("llm_analysis_used") is True
    llm.chat.assert_awaited()


def test_strip_nl2sql_analysis_section_headings():
    from app.llm.graphs.chatbot_nl2sql_answer import strip_nl2sql_analysis_section_headings

    raw = (
        "### 概括\n"
        "已查到1号锅炉负荷421MW。\n\n"
        "### 精简 Markdown 表\n"
        "| 锅炉 | 负荷 |\n| --- | --- |\n| 1号 | 421 |\n\n"
        "### 业务解读\n"
        "处于高负荷区间，建议关注燃烧稳定性。"
    )
    out = strip_nl2sql_analysis_section_headings(raw)
    assert "已查到1号锅炉负荷421MW" in out
    assert "| 1号 | 421 |" in out
    assert "处于高负荷区间" in out
    assert "概括" not in out
    assert "业务解读" not in out
    assert "精简 Markdown 表" not in out
    assert "###" not in out


def test_ensure_nl2sql_partial_rows_note_inserts_after_table():
    from app.llm.graphs.chatbot_nl2sql_answer import (
        ensure_nl2sql_partial_rows_note,
        finalize_streamed_nl2sql_analysis,
        Nl2sqlAnalysisStreamPlan,
    )

    raw = (
        "2号锅炉昨日共发生91次超温。\n\n"
        "| 机组 | 测点 |\n| --- | --- |\n"
        "| 2号 | A |\n| 2号 | B |\n\n"
        "建议关注水冷壁螺旋管段测点。"
    )
    out = ensure_nl2sql_partial_rows_note(raw, total_row_count=91, shown_row_count=2)
    assert "> 共 91 条，上表仅展示其中 2 条代表性明细。" in out
    assert out.index("| 2号 | B |") < out.index("共 91 条")
    assert out.index("共 91 条") < out.index("建议关注")

    # 已有提示不重复
    once = ensure_nl2sql_partial_rows_note(out, total_row_count=91, shown_row_count=2)
    assert once.count("共 91 条") == 1

    plan = Nl2sqlAnalysisStreamPlan(
        system="sys",
        user_content="user",
        table_fallback=(
            "| 机组 | 测点 |\n| --- | --- |\n| 2号 | A |\n| 2号 | B |"
        ),
        display_rows=[{"机组": "2号"}, {"机组": "2号"}],
        total_row_count=91,
        analysis_prompt_row_count=2,
        sql="SELECT 1",
        user_query="查超温",
    )
    from app.llm.graphs.chatbot_nl2sql_answer import NL2SQL_INSIGHT_MARKER

    finalized = finalize_streamed_nl2sql_analysis(
        plan,
        "### 概括\n昨日共91次超温，其中前20条明细数据已展示。\n"
        f"{NL2SQL_INSIGHT_MARKER}\n"
        "### 业务解读\n请现场核对。",
    )
    assert "### 概括" not in finalized.answer_text
    assert "### 业务解读" not in finalized.answer_text
    assert NL2SQL_INSIGHT_MARKER not in finalized.answer_text
    assert "前20条" not in finalized.answer_text
    assert "前2条明细已展示" in finalized.answer_text
    assert "> 共 91 条，上表仅展示其中 2 条代表性明细。" in finalized.answer_text
    assert finalized.answer_text.index("昨日共91次") < finalized.answer_text.index("| 2号 | A |")
    assert finalized.answer_text.index("| 2号 | B |") < finalized.answer_text.index("请现场核对")


@pytest.mark.asyncio
async def test_summarize_empty_with_llm_guide():
    from datetime import date as date_cls

    llm = MagicMock()
    llm.chat = AsyncMock(return_value="本次无数据，建议核对时间条件或放宽位置表述。")
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type(
            "A",
            (),
            {"chatbot": _cfg(nl2sql_empty_llm_guide_enabled=True)},
        )()
        with patch(
            "app.llm.graphs.chatbot_nl2sql_answer._load_scene_system",
            return_value="sys",
        ):
            result = await summarize_nl2sql_with_llm(
                llm,
                user_query="查台账",
                sql="SELECT 1",
                rows=[],
            )
    assert "核对时间条件" in result.answer_text or "放宽位置表述" in result.answer_text
    assert result.analysis_meta and result.analysis_meta.get("llm_analysis_used") is True
    llm.chat.assert_awaited()
    messages = llm.chat.await_args.kwargs["messages"]
    user_msg = next(m["content"] for m in messages if m.get("role") == "user")
    assert f"今天日期：{date_cls.today().isoformat()}" in user_msg
    assert "0 行" in user_msg
    assert "不是结果过多" in user_msg


def test_format_nl2sql_user_error_hides_technical_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHATBOT_DOMAIN", "boiler")
    from app.llm.graphs.chatbot_business_profile import clear_chatbot_business_profile_cache
    clear_chatbot_business_profile_cache()
    err = NL2SQLExecutionError.from_executor_failure(
        sql="SELECT bad",
        cause=RuntimeError("(1054, \"Unknown column 'x'\")"),
    )
    text = format_nl2sql_user_error(err)
    assert "暂时无法完成本次数据查询" in text
    assert "1054" not in text
    assert "SELECT" not in text


@pytest.mark.asyncio
async def test_run_chatbot_nl2sql_query_returns_friendly_text_on_execution_error(monkeypatch: pytest.MonkeyPatch) -> None:

    monkeypatch.setenv("CHATBOT_DOMAIN", "boiler")
    from app.llm.graphs.chatbot_business_profile import clear_chatbot_business_profile_cache
    clear_chatbot_business_profile_cache()
    nl2sql = MagicMock()
    nl2sql.query = AsyncMock(
        side_effect=NL2SQLExecutionError.from_executor_failure(
            sql="SELECT asd.x",
            cause=RuntimeError("(1054, \"Unknown column 'asd.x'\")"),
        )
    )
    outcome = await run_chatbot_nl2sql_query(
        nl2sql,
        None,
        user_id="u1",
        session_id="s1",
        question="1号锅炉超温统计",
    )
    assert outcome.nl2sql_failed is True
    assert outcome.nl2sql_error_code == "unknown_column"
    assert outcome.terminate_reason == "nl2sql_exec_failed"
    assert "暂时无法完成本次数据查询" in outcome.answer_text
    assert "asd" not in outcome.answer_text
    assert outcome.nl2sql_sql is None
    assert outcome.nl2sql_analysis is None


@pytest.mark.asyncio
async def test_run_chatbot_nl2sql_query_gen_failed_keeps_hitl_contract() -> None:
    nl2sql = MagicMock()
    # djs 的 NL2SQLQueryResponse 可能尚无 gen_fail_reason 字段；空 sql 即视为生成失败
    nl2sql.query = AsyncMock(return_value=NL2SQLQueryResponse(sql="", rows=[]))
    outcome = await run_chatbot_nl2sql_query(
        nl2sql,
        None,
        user_id="u1",
        session_id="s1",
        question="乱问",
    )
    assert outcome.gen_failed is True
    assert outcome.answer_text == ""
    assert outcome.terminate_reason == "nl2sql_gen_failed"
    assert outcome.nl2sql_analysis is None
    assert outcome.gen_fail_reason == "empty_sql"


@pytest.mark.asyncio
async def test_analysis_meta_serializes_decimal_and_datetime():
    from datetime import datetime
    from decimal import Decimal
    import json

    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type("A", (), {"chatbot": _cfg()})()
        result = await summarize_nl2sql_with_llm(
            None,
            user_query="超温",
            sql="SELECT 1",
            rows=[
                {
                    "最高壁温_℃": Decimal("512.30"),
                    "超温时长_秒": Decimal("120"),
                    "超温开始时间": datetime(2026, 7, 16, 10, 0, 0),
                }
            ],
        )
    assert result.analysis_meta is not None
    # finished.meta 必须可被标准 json.dumps 序列化
    payload = json.dumps({"finished": True, "meta": {"nl2sql_analysis": result.analysis_meta}}, ensure_ascii=False)
    assert "512.3" in payload or "512.30" in payload
    assert "2026-07-16" in payload


@pytest.mark.asyncio
async def test_llm_prompt_uses_capped_rows_not_full_json_dump():
    llm = MagicMock()
    llm.chat = AsyncMock(return_value="## 结论\n样本内最高壁温偏高。")
    rows = [{"机组": f"r{i}", "负荷": i} for i in range(60)]
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type(
            "A",
            (),
            {"chatbot": _cfg(nl2sql_llm_analysis_enabled=True, nl2sql_analysis_max_rows=80)},
        )()
        with patch(
            "app.llm.graphs.chatbot_nl2sql_answer._load_scene_system",
            return_value="sys",
        ):
            result = await summarize_nl2sql_with_llm(
                llm,
                user_query="超温明细",
                sql="SELECT 1",
                rows=rows,
            )
    assert result.analysis_meta and result.analysis_meta.get("llm_analysis_used") is True
    call_kwargs = llm.chat.await_args.kwargs
    user_msg = call_kwargs["messages"][1]["content"]
    assert "JSON" not in user_msg
    assert "前 12 行" in user_msg or "12 行" in user_msg
    assert len(user_msg) < 20000
    assert call_kwargs.get("timeout") == 120.0
    assert call_kwargs.get("max_tokens") == 1024


@pytest.mark.asyncio
async def test_llm_prompt_slims_wide_columns():
    llm = MagicMock()
    llm.chat = AsyncMock(return_value="## 结论\n已整理。")
    wide = {
        "机组名称": "1号",
        "测点名称": "P1",
        "排号": 1,
        "管号": 2,
        "设备名称": "屏",
        "设备描述": "desc",
        "管屏名称": "A",
        "横向间距": 1,
        "纵向间距": 2,
        "排数": 3,
        "管数": 4,
        "管屏型号": "M",
        "管屏直径": 5,
        "超温开始时间": "2026-07-16 10:00:00",
        "最高壁温_℃": 512,
        "限值_℃": 480,
        "超温时长_秒": 120,
        "负荷_MW": 300,
        "无关列X": "x",
        "无关列Y": "y",
        "无关列Z": "z",
    }
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type(
            "A",
            (),
            {"chatbot": _cfg(nl2sql_llm_analysis_enabled=True)},
        )()
        with patch(
            "app.llm.graphs.chatbot_nl2sql_answer._load_scene_system",
            return_value="sys",
        ):
            await summarize_nl2sql_with_llm(
                llm,
                user_query="超温明细",
                sql="SELECT 1",
                rows=[wide],
            )
    user_msg = llm.chat.await_args.kwargs["messages"][1]["content"]
    assert "收窄" in user_msg
    assert "最高壁温" in user_msg
    assert "无关列Z" not in user_msg


@pytest.mark.asyncio
async def test_defer_analysis_stream_returns_plan_without_llm():
    llm = MagicMock()
    llm.chat = AsyncMock(return_value="should-not-call")
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type(
            "A",
            (),
            {"chatbot": _cfg(nl2sql_llm_analysis_enabled=True)},
        )()
        with patch(
            "app.llm.graphs.chatbot_nl2sql_answer._load_scene_system",
            return_value="sys",
        ):
            result = await summarize_nl2sql_with_llm(
                llm,
                user_query="超温明细",
                sql="SELECT 1",
                rows=[{"最高壁温_℃": 500, "限值_℃": 480}],
                defer_analysis_stream=True,
            )
    assert result.answer_text == ""
    assert result.stream_plan is not None
    assert result.stream_plan.table_fallback
    assert "sys" == result.stream_plan.system
    llm.chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_iter_analysis_llm_deltas_streams_chunks():
    from app.llm.graphs.chatbot_nl2sql_answer import iter_analysis_llm_deltas

    class _Client:
        async def stream_chat(self, model=None, messages=None, **kwargs):
            assert kwargs.get("timeout") == 120.0
            yield "## "
            yield "结论"

    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type("A", (), {"chatbot": _cfg()})()
        parts = [
            d
            async for d in iter_analysis_llm_deltas(
                _Client(), system="s", user_content="u"
            )
        ]
    assert parts == ["## ", "结论"]


@pytest.mark.asyncio
async def test_finalize_stream_fallback_to_table(monkeypatch: pytest.MonkeyPatch):

    monkeypatch.setenv("CHATBOT_EXPOSE_NL2SQL_SQL_IN_META", "true")
    from app.llm.graphs.chatbot_nl2sql_answer import (
        Nl2sqlAnalysisStreamPlan,
        finalize_streamed_nl2sql_analysis,
    )

    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type("A", (), {"chatbot": _cfg()})()
        plan = Nl2sqlAnalysisStreamPlan(
            system="s",
            user_content="u",
            table_fallback="| a |\n| --- |\n| 1 |",
            display_rows=[{"a": 1}],
            total_row_count=1,
            sql="SELECT 1",
            user_query="q",
        )
        result = finalize_streamed_nl2sql_analysis(plan, "")
    assert "|" in result.answer_text
    assert result.analysis_meta and result.analysis_meta.get("llm_analysis_used") is False

    nl2sql = MagicMock()
    nl2sql.query = AsyncMock(return_value=NL2SQLQueryResponse(sql="SELECT 1", rows=[{"v": 1}]))
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type("A", (), {"chatbot": _cfg()})()
        outcome = await run_chatbot_nl2sql_query(
            nl2sql,
            None,
            user_id="u1",
            session_id="s1",
            question="统计",
        )
    assert outcome.nl2sql_failed is False
    assert "|" in outcome.answer_text
    assert outcome.nl2sql_sql == "SELECT 1"
    assert outcome.nl2sql_analysis is not None


def test_format_nl2sql_user_error_subsidence_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.llm.graphs.chatbot_business_profile import clear_chatbot_business_profile_cache

    monkeypatch.setenv("CHATBOT_DOMAIN", "subsidence")
    clear_chatbot_business_profile_cache()
    err = NL2SQLExecutionError.from_executor_failure(
        sql="SELECT bad",
        cause=RuntimeError("(1064, \"You have an error in your SQL syntax\")"),
    )
    text = format_nl2sql_user_error(err)
    assert "监测数据" in text
    assert "台账" not in text
    assert "锅炉" not in text
    default_text = format_nl2sql_user_error(None)
    assert "行政区" in default_text or "监测" in default_text
    assert "台账" not in default_text


def test_analysis_prompt_version_and_col_priority_subsidence(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.llm.graphs.chatbot_business_profile import clear_chatbot_business_profile_cache
    from app.llm.graphs.chatbot_nl2sql_answer import (
        _active_analysis_col_priority_keys,
        _active_analysis_fallback_system,
        _analysis_prompt_default_version,
        _chatbot_sql_gen_extra_hint,
        _empty_prompt_default_version,
    )

    monkeypatch.setenv("CHATBOT_DOMAIN", "subsidence")
    clear_chatbot_business_profile_cache()
    assert _analysis_prompt_default_version() == "subsidence_v1"
    assert _empty_prompt_default_version() == "subsidence_v1"
    keys = _active_analysis_col_priority_keys()
    assert "total_settle" in keys
    assert "锅炉" not in keys
    fallback = _active_analysis_fallback_system()
    assert "下沉" in fallback
    assert "锅炉" in fallback  # 明确禁止锅炉口吻
    ops_fallback = _active_analysis_fallback_system(user_query="各仪器在线率多少")
    assert "运维" in ops_fallback
    assert "沉降量符号" in ops_fallback or "Δ" in ops_fallback
    from app.llm.graphs.chatbot_nl2sql_answer import _subsidence_data_source_analysis_hint

    settle_hint = _subsidence_data_source_analysis_hint(user_query="朝阳区分层标沉降")
    assert "运维监测" not in settle_hint
    ops_hint = _subsidence_data_source_analysis_hint(user_query="当前有哪些设备告警")
    assert "运维监测" in ops_hint
    hint = _chatbot_sql_gen_extra_hint()
    assert "SELECT" in hint or "用户可读" in hint or "智能客服" in hint
    # 无问句时不附加设备快照规则（避免空 hint 带 DISTINCT ON）
    assert "t_data_wash_fcb" not in hint
    assert "suggested_filters" not in hint
    assert "DISTINCT ON" not in hint
    snap_hint = _chatbot_sql_gen_extra_hint(
        "周村最新的孔隙水压力的监测数据", grain="station", library_id="kxsylj"
    )
    assert "DISTINCT ON (station_name)" in snap_hint
    assert "project_name" in snap_hint
    gnss_hint = _chatbot_sql_gen_extra_hint(
        "周村最新的GNSS监测数据", grain="station", library_id="gnss"
    )
    assert "禁止 SELECT project_name" in gnss_hint
    assert "北京地面沉降监测" in gnss_hint
    assert "Fxx-GNSS" in gnss_hint
    qxz_hint = _chatbot_sql_gen_extra_hint(
        "周村最新的气象站监测数据", grain="station", library_id="qxz"
    )
    assert "禁止 SELECT project_name" in qxz_hint
    assert "Fxx-气象站" in qxz_hint
    period_hint = _chatbot_sql_gen_extra_hint(
        "望京本周的沉降量", grain="station", library_id="fcb", period_eligible=True
    )
    assert "代表标" in period_hint
    # 区级问句追加周期区均聚合约束
    district_hint = _chatbot_sql_gen_extra_hint(
        "哪些行政区近期沉降相对偏大？", grain="district"
    )
    assert "GROUP BY" in district_hint or "行政区" in district_hint
    assert "AVG" in district_hint or "区均" in district_hint
    assert "DISTINCT ON" not in district_hint


def test_split_and_assemble_decoupled_answer():
    from app.llm.graphs.chatbot_nl2sql_answer import (
        NL2SQL_INSIGHT_MARKER,
        assemble_nl2sql_decoupled_answer,
        split_nl2sql_analysis_prose,
        strip_markdown_tables,
    )

    summary, insight = split_nl2sql_analysis_prose(
        f"命中13条。\n{NL2SQL_INSIGHT_MARKER}\n关注F2-1T。"
    )
    assert summary == "命中13条。"
    assert insight == "关注F2-1T。"

    leaked = strip_markdown_tables(
        "概括\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n解读"
    )
    assert "|" not in leaked
    assert "概括" in leaked and "解读" in leaked

    answer = assemble_nl2sql_decoupled_answer(
        summary=summary,
        table_block="| a |\n| --- |\n| 1 |",
        insight=insight,
        data_source_section="**数据来源**\n\n- **数据表**：分层标",
    )
    assert answer.index("命中13条") < answer.index("| a |")
    assert answer.index("| a |") < answer.index("关注F2-1T")
    assert answer.index("关注F2-1T") < answer.index("**数据来源**")


@pytest.mark.asyncio
async def test_iter_fake_stream_chunks_emits_rows():
    from app.llm.graphs.chatbot_nl2sql_answer import iter_fake_stream_chunks

    table = "| a | b |\n| --- | --- |\n| 1 | 2 |\n| 3 | 4 |"
    parts = [p async for p in iter_fake_stream_chunks(table, delay_sec=0)]
    assert parts[0].startswith("| a |")
    assert "| 1 | 2 |" in "".join(parts)
    assert "".join(parts).replace("\r", "") == table


@pytest.mark.asyncio
async def test_summarize_with_marker_keeps_program_table():
    from app.llm.graphs.chatbot_nl2sql_answer import NL2SQL_INSIGHT_MARKER

    llm = MagicMock()
    llm.chat = AsyncMock(
        return_value=f"负荷正常。\n{NL2SQL_INSIGHT_MARKER}\n请关注负荷波动。"
    )
    with patch("app.llm.graphs.chatbot_nl2sql_answer.get_app_config") as gac:
        gac.return_value = type(
            "A",
            (),
            {"chatbot": _cfg(nl2sql_llm_analysis_enabled=True)},
        )()
        with patch(
            "app.llm.graphs.chatbot_nl2sql_answer._load_scene_system",
            return_value="sys",
        ):
            result = await summarize_nl2sql_with_llm(
                llm,
                user_query="本厂1号锅炉当前负荷是多少",
                sql="SELECT load FROM t",
                rows=[{"锅炉": "1号", "负荷": 100}],
            )
    assert "负荷正常" in result.answer_text
    assert "请关注负荷波动" in result.answer_text
    assert NL2SQL_INSIGHT_MARKER not in result.answer_text
    assert "|" in result.answer_text
    assert result.answer_text.index("负荷正常") < result.answer_text.index("|")
    assert result.answer_text.index("|") < result.answer_text.index("请关注负荷波动")
    assert result.analysis_meta is not None
    assert result.analysis_meta.get("llm_analysis_used") is True
