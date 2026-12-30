from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from app.analysis_agent.agents.narrative_react import run_narrative_react
from app.analysis_agent.agents.section_prompt import build_section_user_prompt
from app.analysis_agent.agents.section_result import SectionSynthesisResult
from app.analysis_agent.deterministics.number_guard import (
    collect_allowed_numbers,
    extra_numbers,
    narrative_numbers_allowed,
)
from app.analysis_agent.plans.loader import get_synthesis_template
from app.analysis_agent.renderers import section_data as core
from app.analysis_agent.slots.kinds import AnalysisAgentSlot
from app.core.config import get_app_config
from app.core.logging import get_logger
from app.llm.client import VLLMHttpClient
from app.llm.prompt_registry import PromptTemplateRegistry

logger = get_logger(__name__)

CancelChecker = Callable[[], Awaitable[bool]]
DeltaCallback = Callable[[str], Awaitable[None] | None]

# 数字密的章：与告警章一样真流式；整章结束后校验，只打日志，不覆盖、不重推
_NUMBER_LOCKED_SLOTS = frozenset({"station_ops", "plain_monitoring"})


def _system_prompt(analysis_type: str, prompts: PromptTemplateRegistry) -> str:
    system_tpl, _scene = get_synthesis_template(analysis_type, prompts=prompts)
    default_system = "你是电站锅炉综合分析报告撰写专家。"
    if analysis_type == "overheat_guidance":
        default_system = "你是电站锅炉超温分析报告撰写专家。"
    elif (analysis_type or "").startswith("subsidence_"):
        default_system = (
            "你是北京市地面沉降监测报告撰写专家。"
            "正文禁止出现希腊字母（含Δ、∆、δ）、LaTeX（含\\Delta）、计算公式、英文字段名和「层位0」；"
            "禁止写「Δ<0」「Δ>0」等符号，一律用中文「沉降」「回弹」表述；"
            "表图有符号数中负值为沉降、正值为回弹；正文用绝对值并写「毫米」「回弹」。"
        )
    return (system_tpl.content if system_tpl else "").strip() or default_system


def _should_use_react(*, use_react_agent: bool, slot: AnalysisAgentSlot) -> bool:
    """T2：仅 use_emit_tools 章允许 ReAct；纯叙述走 stream_chat。"""
    if not use_react_agent:
        return False
    return bool(slot.use_emit_tools)


def _log_numbers_result(
    slot_id: str,
    *,
    numbers_ok: bool | None,
    source: str,
    extra: list[str] | None = None,
    reason: str = "",
) -> None:
    """校验结果审计：通过/失败/跳过都打 INFO，不改变已推正文。"""
    ok = "true" if numbers_ok is True else "false" if numbers_ok is False else "skipped"
    parts = [
        f"section numbers result slot={slot_id}",
        f"numbers_ok={ok}",
        f"source={source}",
    ]
    if extra:
        parts.append(f"extra={extra}")
    if reason:
        parts.append(f"reason={reason}")
    logger.info(" ".join(parts))


def _audit_narrative_numbers(
    slot_id: str,
    body: str,
    allowed: set[Any],
    *,
    source: str,
) -> None:
    """只审计，不改 body。"""
    if allowed and body and not narrative_numbers_allowed(body, allowed):
        extras = sorted(str(x) for x in extra_numbers(body, allowed))
        logger.warning(
            "section numbers rejected slot=%s extra=%s",
            slot_id,
            extras,
        )
        _log_numbers_result(slot_id, numbers_ok=False, source=source, extra=extras)
    elif not body:
        _log_numbers_result(slot_id, numbers_ok=None, source=source, reason="empty_body")
    elif not allowed:
        _log_numbers_result(
            slot_id, numbers_ok=None, source=source, reason="empty_allowlist"
        )
    else:
        _log_numbers_result(slot_id, numbers_ok=True, source=source)


def _deterministic_fallback(
    slot: AnalysisAgentSlot,
    gathered_data: dict[str, list[dict]],
    *,
    period_label: str = "",
) -> str:
    if slot.id == "station_ops":
        from app.analysis_agent.deterministics.ops_narrative import render_station_ops_narrative

        return (render_station_ops_narrative(gathered_data) or "").strip()
    if slot.id == "plain_monitoring":
        from app.analysis_agent.deterministics.plain_narrative import (
            render_plain_monitoring_narrative,
        )

        return (
            render_plain_monitoring_narrative(gathered_data, period_label=period_label) or ""
        ).strip()
    return ""


def _build_user_prompt(
    *,
    slot: AnalysisAgentSlot,
    query: str,
    gathered_data: dict[str, list[dict]],
    context_snippets: list[str],
    task_status: dict[str, str] | None,
    intent_context: list[str] | None,
    prepared_viz_note: str = "",
    period_label: str = "",
    monitor_span: str = "",
) -> tuple[str, str]:
    subset = core.resolve_data_subset(gathered_data, slot.source_item_ids, strict=True)
    coverage = core.build_data_coverage_note(subset, task_status=task_status)
    facts = core.build_audit_facts(subset, query, slot_id=slot.id, task_status=task_status)
    span = (monitor_span or "").strip()
    if span and slot.id == "quarterly_preface":
        facts = (
            facts
            + "\n- 监测期: "
            + span
            + "（正文监测期起止必须与此完全一致，禁止按自然季度补全为季初或季末）"
        )
    rag_lines = core.rag_snippets_for_slot(context_snippets, gathered_data, slot.source_item_ids)
    rag_block = ""
    if rag_lines:
        rag_block = "【RAG参考片段】\n" + "\n".join(f"- {s[:800]}" for s in rag_lines)
    prompt = build_section_user_prompt(
        slot=slot,
        query=query,
        coverage=coverage,
        facts=facts,
        rag_block=rag_block,
        intent_context=intent_context,
        prepared_viz_note=prepared_viz_note,
        period_label=period_label,
    )
    return facts, prompt


async def _emit_delta(on_delta: DeltaCallback | None, text: str) -> None:
    if not on_delta or not text:
        return
    maybe = on_delta(text)
    if maybe is not None and hasattr(maybe, "__await__"):
        await maybe  # type: ignore[misc]


async def synthesize_section(
    *,
    prompts: PromptTemplateRegistry,
    slot: AnalysisAgentSlot,
    query: str,
    gathered_data: dict[str, list[dict]],
    context_snippets: list[str],
    task_status: dict[str, str] | None,
    hybrid_rag: Any | None,
    analysis_type: str,
    llm_client: VLLMHttpClient | None = None,
    use_react_agent: bool = False,
    intent_context: list[str] | None = None,
    on_delta: DeltaCallback | None = None,
    cancel_checker: CancelChecker | None = None,
    prepared_viz_note: str = "",
    period_label: str = "",
    monitor_span: str = "",
) -> SectionSynthesisResult:
    """
    llm_section 合成。

    - stream_chat：经 on_delta 真流式推送（运行/平原/告警同一条展示链路）
    - 整章结束后做数字白名单校验，通过与失败都打日志；已推正文不覆盖、不重推
    - 仅当模型一个字都没出来时，才用硬稿占位
    - use_react_agent 且 use_emit_tools：ReAct（整章完成后一次 on_delta 正文）
    """
    fallback = _deterministic_fallback(slot, gathered_data, period_label=period_label)
    facts, user_prompt = _build_user_prompt(
        slot=slot,
        query=query,
        gathered_data=gathered_data,
        context_snippets=context_snippets,
        task_status=task_status,
        intent_context=intent_context,
        prepared_viz_note=prepared_viz_note,
        period_label=period_label,
        monitor_span=monitor_span,
    )
    allowed = collect_allowed_numbers(facts, fallback, period_label, monitor_span)

    if _should_use_react(use_react_agent=use_react_agent, slot=slot) and hybrid_rag is not None:
        try:
            result = await run_narrative_react(
                prompts=prompts,
                slot=slot,
                query=query,
                gathered_data=gathered_data,
                context_snippets=context_snippets,
                task_status=task_status,
                hybrid_rag=hybrid_rag,
                analysis_type=analysis_type,
                user_prompt_override=user_prompt,
                include_emit_tools=True,
            )
            body = (result.markdown or "").strip()
            if (analysis_type or "").startswith("subsidence_") and body:
                body = core.sanitize_report_narrative(body)
                result = SectionSynthesisResult(
                    markdown=body,
                    tables=result.tables,
                    charts=result.charts,
                    table_markdowns=result.table_markdowns,
                )
            _audit_narrative_numbers(slot.id, body, allowed, source="react")
            if not body:
                body = fallback or "（待补充）"
                result = SectionSynthesisResult(markdown=body)
            if body:
                await _emit_delta(on_delta, body)
            return result
        except Exception as exc:  # noqa: BLE001
            logger.warning("section react failed, fallback stream_chat: %s", exc)

    client = llm_client or VLLMHttpClient()
    cfg = get_app_config().analysis_agent
    messages = [
        {"role": "system", "content": _system_prompt(analysis_type, prompts)},
        {"role": "user", "content": user_prompt},
    ]
    stream_kw: dict[str, Any] = {"max_tokens": cfg.narrative_max_tokens}
    is_subsidence = (analysis_type or "").startswith("subsidence_")
    if slot.id in _NUMBER_LOCKED_SLOTS or is_subsidence:
        stream_kw["temperature"] = 0.0
    # 沉降报告先收齐再净化推送，避免流式半截残留「Δ < 0」
    emit_live = not is_subsidence
    buf = ""
    n = 0
    try:
        async for chunk in client.stream_chat(
            model=None,
            messages=messages,
            **stream_kw,
        ):
            if cancel_checker is not None and n % 8 == 0:
                try:
                    if await cancel_checker():
                        break
                except Exception:  # noqa: BLE001
                    pass
            if chunk:
                buf += chunk
                n += 1
                if emit_live:
                    await _emit_delta(on_delta, chunk)
    except Exception as exc:  # noqa: BLE001
        body = buf.strip()
        if is_subsidence and body:
            body = core.sanitize_report_narrative(body)
        if body:
            logger.warning(
                "section stream_chat failed slot=%s, keep streamed: %s", slot.id, exc
            )
            _audit_narrative_numbers(slot.id, body, allowed, source="llm")
            if is_subsidence:
                await _emit_delta(on_delta, body)
            return SectionSynthesisResult(markdown=body)
        if fallback:
            logger.warning(
                "section stream_chat failed slot=%s, use deterministic: %s", slot.id, exc
            )
            _log_numbers_result(
                slot.id,
                numbers_ok=None,
                source="deterministic",
                reason="stream_chat_failed",
            )
            await _emit_delta(on_delta, fallback)
            return SectionSynthesisResult(markdown=fallback)
        raise

    body = buf.strip()
    if is_subsidence and body:
        body = core.sanitize_report_narrative(body)
    _audit_narrative_numbers(slot.id, body, allowed, source="llm")
    if not body:
        body = fallback or "（待补充）"
        await _emit_delta(on_delta, body)
    elif is_subsidence:
        await _emit_delta(on_delta, body)
    return SectionSynthesisResult(markdown=body)


async def iter_synthesize_deltas(
    **kwargs: Any,
) -> AsyncIterator[str]:
    """测试/联调用：仅产出文本增量。"""
    chunks: list[str] = []

    async def _cap(text: str) -> None:
        chunks.append(text)

    await synthesize_section(**kwargs, on_delta=_cap)
    for c in chunks:
        yield c


def section_result_to_slot_output(
    slot: AnalysisAgentSlot,
    result: SectionSynthesisResult,
    *,
    already_streamed: bool = False,
    include_heading: bool = True,
    viz_id_titles: dict[str, str] | None = None,
) -> tuple[Any, list[str]]:
    """
    将 SectionSynthesisResult 转为 SlotOutput。

    already_streamed=True：正文已通过 on_delta 推送，不再返回假切片 chunks（避免重复 SSE）。
    """
    from app.analysis_agent.renderers.section_data import (
        sanitize_report_narrative,
        wrap_narrative_markdown,
    )
    from app.analysis_agent.slots.kinds import SlotOutput

    md = sanitize_report_narrative(result.markdown, viz_id_titles=viz_id_titles)
    if slot.kind == "llm_section" and (slot.static_body or "").strip():
        from app.analysis_agent.renderers.static_narrative import apply_static_narrative

        md = apply_static_narrative(slot.static_body, md)
    md_parts = [md]
    for extra in result.table_markdowns:
        if extra and extra.strip():
            md_parts.append(extra.strip())
    body = "\n\n".join(p for p in md_parts if p)
    title = slot.title.strip()
    wrapped = (
        wrap_narrative_markdown(title, body, include_heading=include_heading)
        if title
        else body + "\n\n"
    )
    table = result.tables[0] if result.tables else None
    charts = list(result.charts)
    if table and slot.chart_when_table and not charts:
        from app.analysis_agent.renderers.charts_extra import chart_from_table

        extra = chart_from_table(
            table_id=table.get("id") or slot.table_id,
            table_kind=table.get("table_kind") or slot.table_kind,
            table=table,
            title=title or slot.title,
        )
        if extra:
            charts.append(extra)
    out = SlotOutput(
        slot.id,
        slot.kind,
        slot.title,
        wrapped,
        table=table,
        chart=charts[0] if charts else None,
        charts=charts,
    )
    if already_streamed:
        return out, []
    chunk_size = max(1, int(get_app_config().analysis_agent.stream_chunk_chars))
    chunks = [wrapped[i : i + chunk_size] for i in range(0, len(wrapped), chunk_size)] or [wrapped]
    return out, chunks
