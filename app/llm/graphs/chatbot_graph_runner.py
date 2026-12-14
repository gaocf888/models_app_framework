from __future__ import annotations

import re
import time
import asyncio
from typing import Any, AsyncIterator, Dict, List, Optional

from app.conversation.manager import ConversationManager
from app.core.config import get_app_config
from app.core.logging import get_logger
from app.llm.client import VLLMHttpClient
from app.llm.graphs.langgraph_redis_checkpointer import open_langgraph_redis_saver
from app.llm.langsmith_tracker import LangSmithTracker
from app.llm.prompt_registry import PromptTemplateRegistry
from app.models.chatbot import ChatRequest
from app.rag.agentic import AgenticRAGService, RAGContext, RAGMode
from app.rag.hybrid_rag_service import HybridRAGService
from app.rag.rag_service import RAGService

from .chatbot_citation_stream import CitationStreamParser, citation_stream_enabled, max_citation_ref_index
from .chatbot_follow_up import build_suggested_questions
from .chatbot_graph_state import ChatbotGraphState
from .chatbot_intent import classify_chatbot_intent_async
from .chatbot_nl2sql_answer import (
    NL2SQL_INSIGHT_MARKER,
    Nl2sqlAnalysisStreamPlan,
    align_nl2sql_shown_count_claims,
    assemble_nl2sql_decoupled_answer,
    build_nl2sql_program_table_block,
    count_markdown_table_data_rows,
    finalize_streamed_nl2sql_analysis,
    holdback_partial_marker,
    iter_analysis_llm_deltas,
    iter_fake_stream_chunks,
    run_chatbot_nl2sql_query,
    strip_markdown_tables,
    strip_nl2sql_analysis_section_headings,
    strip_sql_fences_from_analysis,
)
from .chatbot_rag_citations import chunks_to_rag_context, filter_rag_citation_dicts
from .chatbot_retrieval_query import build_retrieval_query_with_anaphora, format_rag_snippets_system_block
from .chatbot_faq_soft_direct import (
    evaluate_faq_soft_direct,
    format_rag_snippets_for_generation,
    snippets_for_llm_generation,
)
from .chatbot_rag_scope import augment_retrieval_query_for_plant_kb, resolve_rag_namespace
from .chatbot_business_profile import get_chatbot_business_profile, get_chatbot_retrieve_exclude_namespaces
from .chatbot_dialogue_anchor import build_dialogue_anchor_block
from .chatbot_anaphora_detect import classify_anaphora_rules
from .chatbot_anaphora_llm import maybe_apply_coref_llm
from .chatbot_anaphora_store import get_anaphora_slots, slot_bullets_list, update_anaphora_slots_after_assistant
from .chatbot_similar_cases import (
    FaultCaseGateInput,
    format_similar_cases_block,
    retrieve_similar_case_snippets,
    run_fault_case_gate_decision,
)
from app.llm.context_budget import ensure_chatbot_stream_max_tokens
from .chatbot_llm_messages import assemble_chatbot_llm_messages, trim_history_and_build_chatbot_messages
from app.services.nl2sql_service import NL2SQLService
from app.services.chatbot_image_utils import build_user_message_with_images
from app.services.chatbot_outline import ChatbotOutlineStore
from app.conversation.message_id import build_conversation_message_id

logger = get_logger(__name__)


class ChatbotLangGraphRunner:
    """
    智能客服 LangGraph 运行器（流式主链路）。

    这层负责“编排”，不负责“模型协议”：
    - 编排侧：意图判断、RAG 路由、C-RAG 重试、Hybrid 综合、消息组装、终止语义；
    - 执行侧：仍使用现有 `VLLMHttpClient.stream_chat` 发起模型流式调用。

    langgraph 为硬依赖：图编译失败直接报错，无顺序节点回退。
    流式 token / citation / NL2SQL 分析 yield 仍在 Runner 图后执行。
    """

    def __init__(
        self,
        rag_service: RAGService,
        conv_manager: ConversationManager,
        llm_client: VLLMHttpClient,
        prompt_registry: PromptTemplateRegistry,
        outline_store: ChatbotOutlineStore | None = None,
    ) -> None:
        self._rag = rag_service
        self._hybrid_rag = HybridRAGService(rag_service=rag_service)
        self._agentic_rag = AgenticRAGService(rag_service=rag_service, default_mode=RAGMode.BASIC)
        self._conv = conv_manager
        self._llm = llm_client
        self._prompts = prompt_registry
        self._outline_store = outline_store
        self._nl2sql = NL2SQLService(conv_manager=self._conv)
        self._ls = LangSmithTracker()

        cfg = get_app_config().chatbot
        self._intent_enabled = cfg.intent_enabled
        self._intent_output_labels = {x.strip().lower() for x in (cfg.intent_output_labels or []) if x.strip()}
        self._crag_enabled = cfg.crag_enabled
        self._persist_partial = cfg.persist_partial_on_disconnect
        self._max_graph_latency_ms = max(1000, int(cfg.max_graph_latency_ms))
        self._history_limit = max(1, int(cfg.history_limit))
        self._max_attempts = max(1, int(cfg.crag_max_attempts))
        self._min_score = max(0.0, min(1.0, float(cfg.crag_min_score)))
        self._rag_mode = (cfg.rag_engine_mode or "agentic").lower()
        self._rag_fallback = (cfg.rag_engine_fallback or "hybrid").lower()
        self._rewrite_max_len = max(20, int(cfg.max_rewrite_query_length))
        self._checkpoint_backend = (cfg.checkpoint_backend or "none").lower()
        self._checkpoint_redis_url = cfg.checkpoint_redis_url
        self._checkpoint_namespace = cfg.checkpoint_namespace or "chatbot_graph"
        self._similar_case_enabled = bool(cfg.similar_case_enabled)
        self._similar_case_namespace = (cfg.similar_case_namespace or "事故案例").strip() or "事故案例"
        self._similar_case_top_k = max(1, int(cfg.similar_case_top_k))
        self._fault_detect_enabled = bool(cfg.fault_detect_enabled)
        self._fault_vision_enabled = bool(cfg.fault_vision_enabled)
        self._fault_detect_mode = (cfg.fault_detect_mode or "hybrid").lower()
        self._fault_min_confidence = max(0.0, min(1.0, float(cfg.fault_min_confidence)))
        self._nl2sql_route_enabled_cfg = bool(cfg.nl2sql_route_enabled)
        self._main_llm_temperature = cfg.main_llm_temperature
        self._default_prompt_version = (cfg.default_prompt_version or "subsidence_v1").strip()
        self._suggested_questions_enabled = bool(cfg.suggested_questions_enabled)
        self._suggested_questions_max = max(1, min(10, int(cfg.suggested_questions_max)))

        self._anaphora_config_path = cfg.anaphora_config_path
        self._anaphora_retrieval_fusion = bool(cfg.anaphora_retrieval_fusion_enabled)
        self._anaphora_fusion_max_chars = max(800, int(cfg.anaphora_fusion_max_chars))
        self._anaphora_anchor_enabled = bool(cfg.anaphora_anchor_block_enabled)
        self._anaphora_anchor_max_chars = max(400, int(cfg.anaphora_anchor_max_chars))
        self._anaphora_slots_enabled = bool(cfg.anaphora_slots_enabled)
        self._anaphora_slots_max_bullets = max(2, min(20, int(cfg.anaphora_slots_max_bullets)))
        self._anaphora_llm_gate = bool(cfg.anaphora_llm_gate_enabled)
        self._anaphora_llm_timeout = float(cfg.anaphora_llm_timeout_sec)
        self._anaphora_llm_model = cfg.anaphora_llm_model
        self._anaphora_expose_meta = bool(cfg.anaphora_expose_meta)
        self._plant_kb_enabled = bool(cfg.plant_kb_enabled)
        self._plant_kb_namespace = (cfg.plant_kb_namespace or "Power_plant_knowledge").strip()
        self._plant_kb_query_boost = (cfg.plant_kb_query_boost_name or "").strip()
        self._plant_kb_fallback_on_empty = bool(cfg.plant_kb_fallback_on_empty)
        self._plant_kb_history_continuation = bool(cfg.plant_kb_history_continuation)
        _biz = get_chatbot_business_profile(getattr(cfg, "business_domain", None))
        self._locale_markers = tuple(_biz.locale_kb.markers or ())
        self._text_clarify = (
            _biz.clarify_text
            or "为了更准确地回答你，请补充更具体的信息：你要咨询的是哪一项业务、当前遇到的具体问题现象，以及你期望的结果。"
        ).strip()
        self._text_unsafe = (
            _biz.unsafe_text
            or "当前问题涉及安全策略，暂不支持直接回答。请联系人工客服进一步处理。"
        ).strip()
        self._text_handoff = (
            _biz.handoff_text
            or "该问题建议转人工处理。请提供联系方式与问题详情，我们将尽快协助你。"
        ).strip()
        self._text_smalltalk = (
            _biz.smalltalk_text
            or "你好，我在这里。你可以告诉我你想咨询的具体业务问题，我会尽力帮你解决。"
        ).strip()
        # 高分 FAQ 软直通：生成阶段跳过 history_messages，避免旧 assistant 答案带偏复述（默认开）
        self._faq_soft_direct_enabled = bool(cfg.faq_soft_direct_enabled)
        self._faq_soft_direct_min_score = float(cfg.faq_soft_direct_min_score)
        self._faq_soft_direct_snippet_top_n = max(1, int(cfg.faq_soft_direct_snippet_top_n))
        self._llm_context_total_tokens = max(2048, int(cfg.llm_context_total_tokens))
        self._llm_completion_slack_tokens = max(64, int(cfg.llm_completion_budget_slack_tokens))
        self._history_trim_enabled = bool(cfg.history_trim_enabled)
        self._history_trim_min_keep = max(0, int(cfg.history_trim_min_keep))
        llm_cfg = get_app_config().llm
        default_model = llm_cfg.default_model
        model_entry = llm_cfg.models.get(default_model)
        self._main_llm_max_tokens = max(64, int(getattr(model_entry, "max_tokens", 2048) or 2048))

        self._graph = self._build_graph()

    def _build_graph(self):
        try:
            from langgraph.graph import END, StateGraph  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "langgraph is required for ChatbotLangGraphRunner; install langgraph and retry."
            ) from exc

        # 图编排分三段（请保持该顺序，避免行为回退）：
        # 1) 输入预处理：模板/历史/意图
        # 2) 知识检索：引擎选择 -> 召回 -> 质量判定 -> 可选 C-RAG 重试
        # 3) 生成收敛：构建模型消息或直接澄清，最终统一 finalize
        graph = StateGraph(ChatbotGraphState)
        graph.add_node("load_prompt_template", self._node_load_prompt_template)
        graph.add_node("load_history", self._node_load_history)
        graph.add_node("intent_classify", self._node_intent_classify)
        graph.add_node("fault_case_gate", self._node_fault_case_gate)
        # 预留分支：先放节点，默认不放量（由 intent 输出标签控制）。
        graph.add_node("unsafe_guard", self._node_unsafe_guard)
        graph.add_node("handoff_human", self._node_handoff_human)
        graph.add_node("smalltalk_generate", self._node_smalltalk_generate)
        graph.add_node("select_rag_engine", self._node_select_rag_engine)
        graph.add_node("rag_scope_resolve", self._node_rag_scope_resolve)
        graph.add_node("kb_retrieve", self._node_kb_retrieve)
        graph.add_node("kb_quality_check", self._node_kb_quality_check)
        graph.add_node("kb_rewrite_query", self._node_kb_rewrite_query)
        graph.add_node("kb_build_messages", self._node_kb_build_messages)
        graph.add_node("clarify_build_response", self._node_clarify_build_response)
        graph.add_node("nl2sql_answer", self._node_nl2sql_answer)
        graph.add_node("data_query_kb_light", self._node_data_query_kb_light)
        graph.add_node("hybrid_acquire", self._node_hybrid_acquire)
        graph.add_node("hybrid_synthesize", self._node_hybrid_synthesize)
        graph.add_node("finalize", self._node_finalize)
        graph.add_node("similar_cases_retrieve", self._node_similar_cases_retrieve)
        graph.add_node("suggest_followups", self._node_suggest_followups)

        # 入口固定为模板加载：
        # - 保证每轮都有一致 system prompt；
        # - 避免后续节点重复处理“模板缺失”分支。
        graph.set_entry_point("load_prompt_template")
        graph.add_edge("load_prompt_template", "load_history")
        graph.add_edge("load_history", "intent_classify")
        graph.add_edge("intent_classify", "fault_case_gate")
        # 意图路由（在故障域/相似案例门控之后，状态已含 need_similar_cases 等）：
        # - kb_qa → RAG；data_query → nl2sql_answer → data_query_kb_light（查数后再做轻量知识检索写引用）；
        # - hybrid_qa → 双臂综合（会改写主答，与 data_query_kb_light「不改写主答」区分）；
        # - unsafe / handoff_human / smalltalk 仍为占位，默认不放量。
        graph.add_conditional_edges(
            "fault_case_gate",
            self._route_by_intent,
            {
                "kb_qa": "select_rag_engine",
                "data_query": "nl2sql_answer",
                "hybrid_qa": "hybrid_acquire",
                "clarify": "clarify_build_response",
                "unsafe": "unsafe_guard",
                "handoff_human": "handoff_human",
                "smalltalk": "smalltalk_generate",
            },
        )
        graph.add_edge("unsafe_guard", "finalize")
        graph.add_edge("handoff_human", "finalize")
        graph.add_edge("smalltalk_generate", "finalize")
        graph.add_edge("nl2sql_answer", "data_query_kb_light")
        graph.add_edge("data_query_kb_light", "finalize")
        graph.add_edge("hybrid_acquire", "hybrid_synthesize")
        graph.add_edge("hybrid_synthesize", "finalize")
        graph.add_edge("select_rag_engine", "rag_scope_resolve")
        graph.add_edge("rag_scope_resolve", "kb_retrieve")
        graph.add_edge("kb_retrieve", "kb_quality_check")
        # 质量路由（C-RAG 核心）：
        # - retry: 低分且重试预算未耗尽
        # - clarify: 低分且预算耗尽（避免继续“硬答”）
        # - build: 质量达标，进入生成阶段
        graph.add_conditional_edges(
            "kb_quality_check",
            self._route_after_quality_check,
            {
                "retry": "kb_rewrite_query",
                "build": "kb_build_messages",
                "clarify": "clarify_build_response",
            },
        )
        graph.add_edge("kb_rewrite_query", "kb_retrieve")
        graph.add_edge("kb_build_messages", "finalize")
        graph.add_edge("clarify_build_response", "finalize")
        graph.add_edge("finalize", "similar_cases_retrieve")
        graph.add_edge("similar_cases_retrieve", "suggest_followups")
        graph.add_edge("suggest_followups", END)
        checkpointer = self._build_checkpointer()
        if checkpointer is not None:
            return graph.compile(checkpointer=checkpointer)
        return graph.compile()

    def _build_checkpointer(self):
        """
        构建 LangGraph checkpoint（可选）。

        当前策略：
        - none：不启用（默认）；
        - memory：进程内 checkpoint（仅开发/测试）；
        - redis：尝试使用 redis checkpointer，依赖缺失时降级 none。
        """
        backend = self._checkpoint_backend
        if backend == "none":
            return None
        if backend == "memory":
            try:
                from langgraph.checkpoint.memory import MemorySaver  # type: ignore[import-not-found]

                logger.info("ChatbotLangGraphRunner: memory checkpoint enabled.")
                return MemorySaver()
            except Exception as exc:  # noqa: BLE001
                logger.warning("ChatbotLangGraphRunner: memory checkpointer unavailable: %s", exc)
                return None
        if backend == "redis":
            if not self._checkpoint_redis_url:
                logger.warning("ChatbotLangGraphRunner: redis checkpoint backend selected but URL missing.")
                return None
            saver = open_langgraph_redis_saver(
                self._checkpoint_redis_url,
                log_prefix="ChatbotLangGraphRunner",
            )
            if saver is None:
                return None
            logger.info(
                "ChatbotLangGraphRunner: redis checkpoint enabled namespace=%s",
                self._checkpoint_namespace,
            )
            return saver
        logger.warning("ChatbotLangGraphRunner: unknown checkpoint backend=%s, disable checkpoint.", backend)
        return None

    async def run_stream(self, req: ChatRequest) -> AsyncIterator[str]:
        """
        运行图并流式返回文本增量。

        行为约定：
        - 正常：落库 user + assistant；
        - 异常：落库 user，不落 assistant；
        - 客户端断开（由上层中断迭代）：若已产生部分文本，按配置决定是否落 partial。
        """
        async for event in self.run_stream_events(req):
            if event.get("type") == "delta":
                yield str(event.get("delta") or "")

    async def run_stream_events(
        self,
        req: ChatRequest,
        model_req: ChatRequest | None = None,
        stream_id: str | None = None,
        cancel_checker: Any | None = None,
        original_image_urls: List[str] | None = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """
        运行图并输出结构化事件。

        事件类型：
        - delta: 增量文本
        - citation: 知识引用 ``{"ref_index": n}``（SSE 映射为 ``citation_ref``）
        - finished: 完成事件（含 meta）
        """
        # state 在一次请求生命周期内共享；每个节点只增量更新自己负责字段。
        state = self._initial_state(req, model_req=model_req, original_image_urls=original_image_urls)
        start_ts = time.perf_counter()
        # 观测旁路：请求级 request_id（不改变业务字段语义，仅写入 finished.meta）
        import uuid as _uuid

        trace_request_id = str(_uuid.uuid4())
        state["trace_request_id"] = trace_request_id
        try:
            state = await self._run_graph(state)
            self._ensure_within_latency(start_ts)

            if state.get("nl2sql_analysis_stream_plan"):
                async for ev in self._emit_nl2sql_analysis_stream(
                    state, req, start_ts, stream_id, cancel_checker, persist_mode="success"
                ):
                    yield ev
                return

            pre_answer = (state.get("answer_text") or "").strip()
            llm_messages = state.get("llm_messages") or []
            # 意图澄清、或仅有固定话术而无 llm_messages（如检索触发的澄清/占位分支）
            no_stream_path = state.get("intent_label") == "clarify" or (bool(pre_answer) and not llm_messages)
            if no_stream_path:
                if await self._is_cancelled(req, stream_id, cancel_checker):
                    self._persist_disconnect(state, req, "")
                    state["status"] = "aborted"
                    state["terminate_reason"] = "user_cancelled"
                    yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
                    return
                answer = strip_sql_fences_from_analysis(pre_answer)
                extra = self._maybe_similar_cases_extra(state)
                state["similar_cases_appended"] = bool(extra)
                full = (answer + extra).strip()
                await self._fill_suggested_questions(state, req, full)
                self._persist_success(state, req, full, is_partial=False, terminate_reason=None)
                if answer:
                    yield {"type": "delta", "delta": answer}
                if extra:
                    yield {"type": "delta", "delta": extra}
                yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
                return

            parts: List[str] = []
            cite_parser: CitationStreamParser | None = None
            if citation_stream_enabled(list(state.get("rag_citations") or [])):
                cite_parser = CitationStreamParser(
                    max_ref_index=max_citation_ref_index(list(state.get("rag_citations") or []))
                )
            requested_max = int(state.get("llm_max_tokens") or self._main_llm_max_tokens)
            safe_max = ensure_chatbot_stream_max_tokens(
                list(llm_messages),
                requested_max_tokens=requested_max,
                context_total_tokens=self._llm_context_total_tokens,
                slack_tokens=self._llm_completion_slack_tokens,
            )
            if safe_max < requested_max:
                logger.info(
                    "chatbot.stream_max_tokens adjusted requested=%s safe=%s",
                    requested_max,
                    safe_max,
                )
            stream_kw: Dict[str, Any] = {"max_tokens": safe_max}
            if self._main_llm_temperature is not None:
                stream_kw["temperature"] = float(self._main_llm_temperature)
            try:
                async for delta in self._llm.stream_chat(model=None, messages=llm_messages, **stream_kw):  # type: ignore[arg-type]
                    if await self._is_cancelled(req, stream_id, cancel_checker):
                        partial = "".join(parts).strip()
                        self._persist_disconnect(state, req, partial)
                        state["status"] = "aborted"
                        state["terminate_reason"] = "user_cancelled"
                        yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
                        return
                    self._ensure_within_latency(start_ts)
                    parts.append(delta)
                    state["answer_parts"] = list(parts)
                    if cite_parser is None:
                        yield {"type": "delta", "delta": delta}
                    else:
                        for ev in cite_parser.feed(delta):
                            yield ev
                if cite_parser is not None:
                    for ev in cite_parser.flush():
                        yield ev
            except TimeoutError as exc:
                # 与 MAX_GRAPH_LATENCY_MS 同源：总耗时（图+RAG+流式）超预算。
                # 若已向前端输出过 delta，再抛给上层会变成未处理异常；此处改为 finished + partial 落库，避免重复回答。
                if "latency budget exceeded" not in str(exc):
                    raise
                partial = strip_sql_fences_from_analysis("".join(parts).strip())
                logger.warning(
                    "chatbot.stream stopped by latency budget: partial_chars=%s budget_ms=%s",
                    len(partial),
                    self._max_graph_latency_ms,
                )
                state["terminate_reason"] = "latency_budget_exceeded"
                state["similar_cases_appended"] = False
                if partial:
                    await self._fill_suggested_questions(state, req, partial)
                    self._persist_success(
                        state,
                        req,
                        partial,
                        is_partial=True,
                        terminate_reason="latency_budget_exceeded",
                    )
                else:
                    await self._fill_suggested_questions(state, req, "")
                    state["status"] = "failed"
                    self._persist_failure(state, req)
                yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
                return

            answer = strip_sql_fences_from_analysis("".join(parts).strip())
            extra = self._maybe_similar_cases_extra(state)
            state["similar_cases_appended"] = bool(extra)
            if extra:
                yield {"type": "delta", "delta": extra}
            full_stream = (answer + extra).strip()
            await self._fill_suggested_questions(state, req, full_stream)
            self._persist_success(state, req, full_stream, is_partial=False, terminate_reason=None)
            yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
        except GeneratorExit:
            # 客户端主动断开：
            # - 这是“正常中断”而非服务异常；
            # - 按配置决定是否落 partial，便于下一轮会话续接。
            partial = "".join(state.get("answer_parts") or []).strip()
            self._persist_disconnect(state, req, partial)
            state["status"] = "aborted"
            state["terminate_reason"] = "client_disconnect"
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("ChatbotLangGraphRunner.run_stream failed: %s", exc)
            state["status"] = "failed"
            state["error"] = str(exc)
            self._persist_failure(state, req)
            raise
        finally:
            # 统一执行轨迹旁路（不改变业务结果）
            try:
                from app.observability.trace_recorder import TraceRecorder

                status_raw = str(state.get("status") or "success")
                if status_raw in {"failed", "error"}:
                    tr_status = "failed"
                elif status_raw in {"aborted", "cancelled"}:
                    tr_status = "aborted"
                elif bool(state.get("is_partial")):
                    tr_status = "partial"
                else:
                    tr_status = "success"
                tr = TraceRecorder.start(
                    module="chatbot",
                    request_id=str(state.get("trace_request_id") or stream_id or ""),
                    kind="request",
                    scene=str(state.get("intent_label") or "") or None,
                    user_id=req.user_id,
                    session_id=req.session_id,
                    meta={
                        "stream_id": stream_id,
                        "prompt_variant": state.get("prompt_variant"),
                        "terminate_reason": state.get("terminate_reason"),
                    },
                )
                # 用关键状态字段投影节点（不侵入图节点实现）
                if state.get("intent_label"):
                    tr.record_node("intent", attributes={"intent_label": state.get("intent_label")})
                if state.get("used_rag") or int(state.get("retrieval_attempts") or 0) > 0:
                    tr.record_node(
                        "retrieve",
                        attributes={
                            "retrieval_attempts": int(state.get("retrieval_attempts") or 0),
                            "rag_engine": state.get("rag_engine"),
                        },
                    )
                if state.get("used_nl2sql"):
                    tr.record_node(
                        "nl2sql",
                        status="failed" if state.get("nl2sql_failed") else "success",
                        attributes={"nl2sql_failed": bool(state.get("nl2sql_failed"))},
                    )
                tr.record_node("answer", status="failed" if tr_status == "failed" else "success")
                if state.get("nl2sql_failed"):
                    tr.add_degrade("nl2sql_failed")
                tr.finalize(status=tr_status)  # type: ignore[arg-type]
            except Exception:  # noqa: BLE001
                pass
            if self._ls.enabled:
                self._ls.log_run(
                    name="chatbot_langgraph_stream",
                    run_type="chain",
                    inputs={
                        "user_id": req.user_id,
                        "session_id": req.session_id,
                        "query": req.query,
                        "enable_rag": req.enable_rag,
                        "enable_context": req.enable_context,
                    },
                    outputs=self._build_finished_meta(state, start_ts, stream_id),
                    metadata={
                        "error": state.get("error"),
                        "prompt_variant": state.get("prompt_variant"),
                        "terminate_reason": state.get("terminate_reason"),
                        "request_id": state.get("trace_request_id"),
                    },
                    module="chatbot",
                )

    def _initial_state(
        self,
        req: ChatRequest,
        model_req: ChatRequest | None = None,
        original_image_urls: List[str] | None = None,
    ) -> ChatbotGraphState:
        original_urls = [u for u in (original_image_urls or []) if isinstance(u, str) and u.strip()]
        eff_req = model_req or req
        return {
            "user_id": req.user_id,
            "session_id": req.session_id,
            "query": eff_req.query,
            "original_image_urls": original_urls,
            "image_urls": [u for u in req.image_urls if isinstance(u, str) and u.strip()],
            "enable_rag": bool(req.enable_rag),
            "enable_context": bool(req.enable_context),
            "enable_nl2sql_route": bool(req.enable_nl2sql_route) and self._nl2sql_route_enabled_cfg,
            "client_prompt_version": (str(req.prompt_version).strip() if req.prompt_version else None),
            "history_limit": self._history_limit,
            "context_snippets": [],
            "rag_citations": [],
            "retrieval_score": 0.0,
            "retrieval_attempts": 0,
            "rag_namespace": None,
            "rag_scope_reason": "",
            "rag_scope_fallback": False,
            "rag_query_boost": None,
            "intent_label": "kb_qa",
            "intent_confidence": 0.0,
            "intent_reason": "",
            "status": "started",
            "used_rag": False,
            "used_nl2sql": False,
            "nl2sql_sql": "",
            "nl2sql_failed": False,
            "nl2sql_error_code": None,
            "nl2sql_analysis": None,
            "nl2sql_analysis_stream_plan": None,
            "suggested_questions": [],
            "error": None,
            "answer_parts": [],
            "answer_text": "",
            "need_similar_cases": False,
            "case_rag_query": "",
            "fault_detect_sources": [],
            "fault_detect_confidence": 0.0,
            "enable_fault_vision": req.enable_fault_vision,
            "similar_cases_appended": False,
            "similar_cases_block": "",
            "hybrid_degraded": "",
        }

    @staticmethod
    def _merge_graph_state(base: ChatbotGraphState, patch: ChatbotGraphState) -> ChatbotGraphState:
        merged = dict(base)
        merged.update(patch)
        return merged  # type: ignore[return-value]

    def _should_append_similar_cases(self, state: ChatbotGraphState) -> bool:
        if state.get("intent_label") == "data_query":
            return False
        if not state.get("need_similar_cases"):
            return False
        if state.get("intent_label") == "clarify":
            return False
        if state.get("terminate_reason") == "need_clarify":
            return False
        return True

    def _maybe_similar_cases_extra(self, state: ChatbotGraphState) -> str:
        return str(state.get("similar_cases_block") or "")

    def _ensure_within_latency(self, start_ts: float) -> None:
        elapsed_ms = int((time.perf_counter() - start_ts) * 1000)
        if elapsed_ms > self._max_graph_latency_ms:
            raise TimeoutError(
                f"chatbot graph latency budget exceeded: elapsed_ms={elapsed_ms}, budget_ms={self._max_graph_latency_ms}"
            )

    async def _run_graph(self, state: ChatbotGraphState) -> ChatbotGraphState:
        if self._graph is None:
            raise RuntimeError(
                "Chatbot LangGraph is not compiled; langgraph is a hard dependency."
            )
        return await self._graph.ainvoke(state)

    async def _node_load_prompt_template(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # 模板策略入口：
        # - 继续复用 PromptTemplateRegistry，保持与历史模板策略兼容；
        # - 若模板缺失，使用固定兜底 system_prompt，防止下游节点判空分叉。
        client_ver = state.get("client_prompt_version")
        if client_ver:
            tpl = self._prompts.get_template(scene="chatbot", user_id=state["user_id"], version=str(client_ver))
        else:
            tpl = self._prompts.get_template(
                scene="chatbot",
                user_id=state["user_id"],
                version=None,
                default_version=self._default_prompt_version,
            )
        out: ChatbotGraphState = {}
        if tpl and tpl.content:
            out["system_prompt"] = tpl.content
            out["prompt_template_id"] = str(getattr(tpl, "id", "") or "")
            out["prompt_version"] = str(getattr(tpl, "version", "") or "")
            out["prompt_variant"] = str(getattr(tpl, "name", "") or "")
        else:
            out["system_prompt"] = "你是一个专业的中文智能客服助手。"
            out["prompt_template_id"] = None
            out["prompt_version"] = None
            out["prompt_variant"] = None
        return out

    async def _node_load_history(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # 关闭上下文时跳过历史读取，保持“每轮独立”语义。
        # 注意：是否写入本轮消息由持久化节点决定，这里只控制“读历史”。
        if not state.get("enable_context", True):
            return {"status": "started"}
        history = self._conv.get_recent_history(
            state["user_id"],
            state["session_id"],
            limit=int(state.get("history_limit", self._history_limit)),
        )
        return {"history_messages": history}

    async def _node_intent_classify(self, state: ChatbotGraphState) -> ChatbotGraphState:
        if not self._intent_enabled:
            return {"intent_label": "kb_qa", "intent_confidence": 1.0, "intent_reason": "intent_disabled", "status": "intented"}
        q = (state.get("query") or "").strip()
        imgs = [u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()]
        hist = state.get("history_messages") if state.get("enable_context", True) else None
        ir = await classify_chatbot_intent_async(
            q,
            enable_nl2sql_route=bool(state.get("enable_nl2sql_route")),
            image_urls=imgs,
            history_messages=list(hist) if hist else None,
        )
        label, reason, conf = ir.intent_label, ir.intent_reason, ir.intent_confidence
        ctx_summary, prev_task = ir.history_summary, ir.prev_task_type
        if label not in self._intent_output_labels:
            reason = f"label_not_enabled:{label}|{reason}"
            label = "kb_qa"
            conf = min(conf, 0.6)
        logger.info(
            "chatbot.intent decision backend=%s label=%s reason=%s conf=%.3f enable_nl2sql=%s has_images=%s "
            "query_len=%s prev_task=%s ctx_chars=%s",
            get_app_config().chatbot.intent_backend,
            label,
            reason,
            conf,
            bool(state.get("enable_nl2sql_route")),
            bool(imgs),
            len(q),
            prev_task,
            len(ctx_summary),
        )
        return {
            "intent_label": label,
            "intent_reason": reason,
            "intent_confidence": conf,
            "intent_history_summary": ctx_summary[:1200] if ctx_summary else "",
            "intent_prev_task_type": prev_task,
            "status": "intented",
        }

    async def _node_nl2sql_answer(self, state: ChatbotGraphState) -> ChatbotGraphState:
        """结构化问数：NL2SQL + 结果自然语言化（会话写入由 Runner 层统一 persist）。

        有数据且开启收紧分析时：仅完成查数并挂上 stream_plan，正文由 run_stream_events 流式推送。
        """
        q = str(state.get("query") or "")
        outcome = await run_chatbot_nl2sql_query(
            self._nl2sql,
            self._llm,
            user_id=state["user_id"],
            session_id=state["session_id"],
            question=q,
            defer_analysis_stream=True,
        )
        stream_plan = outcome.analysis_stream_plan
        patch: ChatbotGraphState = {
            "answer_text": outcome.answer_text,
            "used_nl2sql": True,
            "nl2sql_sql": outcome.nl2sql_sql or "",
            "nl2sql_analysis": outcome.nl2sql_analysis,
            "nl2sql_analysis_stream_plan": stream_plan.to_state_dict() if stream_plan else None,
            "nl2sql_library_source": outcome.library_source,
            "nl2sql_period_deterministic": outcome.period_deterministic,
            "nl2sql_ops_routed": bool(outcome.ops_routed),
            "used_rag": False,
            "llm_messages": [],
            "context_snippets": [],
        }
        if outcome.gen_failed:
            patch["answer_text"] = (
                "未能生成有效的监测数据查询。请换一种方式描述行政区/站点、时间或监测类型，或改用知识库问答。"
                if (get_chatbot_business_profile().domain == "subsidence")
                else "未能生成有效的 SQL 查询。请换一种方式描述要查的台账或记录条件，或改用知识库问答。"
            )
            patch["nl2sql_failed"] = True
            patch["terminate_reason"] = outcome.terminate_reason or "nl2sql_gen_failed"
            patch["nl2sql_analysis_stream_plan"] = None
            return patch
        if outcome.nl2sql_failed:
            patch["nl2sql_failed"] = True
            patch["nl2sql_error_code"] = outcome.nl2sql_error_code
            patch["terminate_reason"] = outcome.terminate_reason
        return patch

    async def _node_data_query_kb_light(self, state: ChatbotGraphState) -> ChatbotGraphState:
        """
        纯 data_query 在 NL2SQL 后做一次轻量知识检索，写入过滤后的 rag_citations。

        与 hybrid_qa 双臂综合不同：主答仍以监测查询结果为准，不改写 answer_text / 不进入综合生成；
        知识片段仅供结束帧引用与可选轻量佐证。检索失败或无命中时允许 citations 为空。
        """
        if not bool(state.get("enable_rag", True)):
            return {"used_rag": False, "rag_citations": [], "context_snippets": []}

        # 查数失败时仍可尝试给规范侧引用，但不阻塞主答
        m = self._merge_graph_state
        s = m(state, await self._node_select_rag_engine(state))
        s = m(s, await self._node_rag_scope_resolve(s))
        try:
            s = m(s, await self._node_kb_retrieve(s))
        except Exception:
            logger.warning("chatbot.data_query_kb_light retrieve failed", exc_info=True)
            return {"used_rag": False, "rag_citations": [], "context_snippets": []}

        # 写入 state 前即过滤 NL2SQL 三库，避免会话持久化残留
        citations = filter_rag_citation_dicts(list(s.get("rag_citations") or []))
        snippets = list(s.get("context_snippets") or [])
        # 轻量路径：保留引用；snippets 截断，避免后续误当作主生成上下文
        light_snippets = snippets[:3] if snippets else []
        return {
            "used_rag": bool(citations or light_snippets),
            "rag_citations": citations,
            "context_snippets": light_snippets,
            "rag_engine": s.get("rag_engine"),
            "rag_namespace": s.get("rag_namespace"),
            "rag_scope_reason": str(s.get("rag_scope_reason") or "") + "|data_query_kb_light",
            "rag_scope_fallback": bool(s.get("rag_scope_fallback")),
            "retrieval_score": float(s.get("retrieval_score") or 0.0),
            "retrieval_attempts": int(s.get("retrieval_attempts") or 0),
        }

    async def _node_hybrid_acquire(self, state: ChatbotGraphState) -> ChatbotGraphState:
        """并行获取 NL2SQL 与 RAG 证据（Hybrid 路径不做 C-RAG 重试）。"""
        q = str(state.get("query") or "")

        async def _rag_arm() -> ChatbotGraphState:
            m = self._merge_graph_state
            s = m(state, await self._node_select_rag_engine(state))
            s = m(s, await self._node_rag_scope_resolve(s))
            s = m(s, await self._node_kb_retrieve(s))
            return {
                "used_rag": bool(s.get("used_rag")),
                "context_snippets": list(s.get("context_snippets") or []),
                "rag_citations": list(s.get("rag_citations") or []),
                "retrieval_score": float(s.get("retrieval_score") or 0.0),
                "retrieval_attempts": int(s.get("retrieval_attempts") or 0),
                "rag_engine": s.get("rag_engine"),
                "rag_namespace": s.get("rag_namespace"),
                "rag_scope_reason": str(s.get("rag_scope_reason") or ""),
                "rag_scope_fallback": bool(s.get("rag_scope_fallback")),
                "rag_query_boost": s.get("rag_query_boost"),
                "anaphora_type": s.get("anaphora_type"),
                "anaphora_rule_type": s.get("anaphora_rule_type"),
                "anaphora_confidence": s.get("anaphora_confidence"),
                "anaphora_score_gap": s.get("anaphora_score_gap"),
                "anaphora_source": s.get("anaphora_source"),
                "anaphora_slot_bullets": list(s.get("anaphora_slot_bullets") or []),
                "status": s.get("status"),
            }

        outcome, rag_patch = await asyncio.gather(
            run_chatbot_nl2sql_query(
                self._nl2sql,
                self._llm,
                user_id=state["user_id"],
                session_id=state["session_id"],
                question=q,
                defer_analysis_stream=False,
            ),
            _rag_arm(),
        )

        snippets = list(rag_patch.get("context_snippets") or [])
        rag_ok = len(snippets) > 0
        enable_rag = bool(state.get("enable_rag", True))
        nl2sql_fail = bool(outcome.gen_failed or outcome.nl2sql_failed)
        nl2sql_ok = not nl2sql_fail

        if nl2sql_ok and rag_ok:
            hybrid_degraded = ""
        elif nl2sql_fail and rag_ok:
            hybrid_degraded = "nl2sql"
        elif nl2sql_ok and enable_rag and not rag_ok:
            hybrid_degraded = "rag"
        else:
            hybrid_degraded = "both"

        patch: ChatbotGraphState = {
            "used_nl2sql": True,
            "nl2sql_sql": outcome.nl2sql_sql or "",
            "nl2sql_analysis": outcome.nl2sql_analysis,
            "nl2sql_analysis_stream_plan": None,
            "nl2sql_library_source": outcome.library_source,
            "nl2sql_period_deterministic": outcome.period_deterministic,
            "nl2sql_ops_routed": bool(outcome.ops_routed),
            "hybrid_degraded": hybrid_degraded,
            **rag_patch,
        }
        if outcome.gen_failed:
            patch["nl2sql_failed"] = True
            patch["terminate_reason"] = outcome.terminate_reason or "nl2sql_gen_failed"
        elif outcome.nl2sql_failed:
            patch["nl2sql_failed"] = True
            patch["nl2sql_error_code"] = outcome.nl2sql_error_code
            patch["terminate_reason"] = outcome.terminate_reason

        if nl2sql_ok and not rag_ok:
            patch["answer_text"] = outcome.answer_text
        elif nl2sql_fail and rag_ok:
            patch["answer_text"] = ""
        elif nl2sql_ok and rag_ok:
            patch["answer_text"] = outcome.answer_text
        elif not nl2sql_ok and not rag_ok:
            both_failed = (
                get_chatbot_business_profile().hybrid_both_failed
                or "未能同时获取查询结果与知识库依据，请换一种方式描述问题，或拆分为查数与知识问答。"
            ).strip()
            patch["answer_text"] = both_failed
            patch["terminate_reason"] = patch.get("terminate_reason") or "hybrid_both_failed"
        return patch

    async def _node_hybrid_synthesize(self, state: ChatbotGraphState) -> ChatbotGraphState:
        """
        Hybrid 综合：约束/标题来自 domain clarify_texts.yaml（hybrid_*）。
        与 data_query_kb_light 不同：双臂成功时会改写主答进入综合生成。
        引用过滤：retrieve 已 exclude 三库；结束帧再 filter；本节点不改 rag_citations。
        """
        snippets = list(state.get("context_snippets") or [])
        rag_ok = len(snippets) > 0 and bool(state.get("used_rag"))
        nl2sql_ok = bool(state.get("used_nl2sql")) and not bool(state.get("nl2sql_failed"))
        answer_text = (state.get("answer_text") or "").strip()

        if nl2sql_ok and not rag_ok:
            return {"llm_messages": [], "used_rag": False, "answer_text": answer_text}

        if rag_ok and not nl2sql_ok:
            return await self._node_kb_build_messages(state)

        if nl2sql_ok and rag_ok:
            nl2sql_block = answer_text
            if len(nl2sql_block) > 4000:
                nl2sql_block = nl2sql_block[:3990] + "\n…(truncated)"
            rag_block = format_rag_snippets_system_block(snippets)
            biz = get_chatbot_business_profile()
            constraint = (
                biz.hybrid_synth_constraint
                or "【综合回答约束】数值与列表以【查询结果】为准；机理、标准、处置以【知识库】为准；禁止编造表数据；禁止在回答中输出 SQL 或代码块。"
            ).strip()
            q_title = (biz.hybrid_query_result_title or "【查询结果】").strip()
            k_title = (biz.hybrid_kb_title or "【知识库】").strip()
            synth_block = (
                f"{constraint}\n"
                f"{q_title}\n{nl2sql_block}\n"
                f"{k_title}\n{rag_block}"
            )
            system_chunks: List[str] = []
            sp = str(state.get("system_prompt") or "").strip()
            if sp:
                system_chunks.append(sp)
            system_chunks.append(synth_block)
            query = str(state.get("query") or "")
            image_urls = [u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()]
            hist = list(state.get("history_messages") or []) if state.get("enable_context", True) else []

            def build_messages(h: List[Dict[str, Any]], _snippets: List[str]) -> List[Dict[str, Any]]:
                return assemble_chatbot_llm_messages(
                    system_chunks=system_chunks,
                    history=h,
                    query=query,
                    image_urls=image_urls,
                )

            build_result = trim_history_and_build_chatbot_messages(
                hist,
                build_messages=build_messages,
                rag_snippets=[],
                context_total_tokens=self._llm_context_total_tokens,
                requested_max_tokens=self._main_llm_max_tokens,
                slack_tokens=self._llm_completion_slack_tokens,
                trim_enabled=self._history_trim_enabled and bool(hist),
                min_keep=self._history_trim_min_keep,
            )
            return {
                "llm_messages": build_result.messages,
                "llm_max_tokens": build_result.max_tokens,
                "history_trim_dropped": build_result.history_dropped,
                "used_rag": True,
                "used_nl2sql": True,
                "answer_text": "",
            }

        if not (state.get("answer_text") or "").strip():
            both_failed = (
                get_chatbot_business_profile().hybrid_both_failed
                or "未能同时获取查询结果与知识库依据，请换一种方式描述问题，或拆分为查数与知识问答。"
            ).strip()
            return {
                "answer_text": both_failed,
                "llm_messages": [],
                "terminate_reason": state.get("terminate_reason") or "hybrid_both_failed",
            }
        return {"llm_messages": [], "used_rag": False}

    async def _node_similar_cases_retrieve(self, state: ChatbotGraphState) -> ChatbotGraphState:
        if not self._similar_case_enabled or not self._should_append_similar_cases(state):
            return {"similar_cases_block": "", "similar_cases_appended": False}
        q = (state.get("case_rag_query") or state.get("query") or "").strip()
        snippets = retrieve_similar_case_snippets(
            self._hybrid_rag,
            query=q,
            namespace=self._similar_case_namespace,
            top_k=self._similar_case_top_k,
        )
        block = format_similar_cases_block(snippets)
        return {"similar_cases_block": block, "similar_cases_appended": bool(block)}

    async def _node_suggest_followups(self, state: ChatbotGraphState) -> ChatbotGraphState:
        if not self._suggested_questions_enabled:
            return {"suggested_questions": []}
        if state.get("intent_label") == "data_query":
            return {"suggested_questions": []}
        if state.get("nl2sql_analysis_stream_plan"):
            return {}
        llm_messages = state.get("llm_messages") or []
        answer_text = (state.get("answer_text") or "").strip()
        if llm_messages and not answer_text:
            return {}
        if answer_text:
            sq = await build_suggested_questions(
                query=str(state.get("query") or ""),
                answer=answer_text,
                context_snippets=list(state.get("context_snippets") or []),
                intent_label=str(state.get("intent_label") or "kb_qa"),
                llm_client=self._llm,
                max_total=self._suggested_questions_max,
            )
            return {"suggested_questions": sq}
        return {"suggested_questions": []}

    async def _emit_nl2sql_analysis_stream(
        self,
        state: ChatbotGraphState,
        req: ChatRequest,
        start_ts: float,
        stream_id: str | None,
        cancel_checker: Any | None = None,
        *,
        persist_mode: str = "success",
    ) -> AsyncIterator[Dict[str, Any]]:
        """
        NL2SQL 定稿流式：
        1) 真流式推 LLM 概括；
        2) 假流式推程序表（与 LLM 解读生成并行缓冲）；
        3) 真流式推 LLM 解读；
        4) 假流式推「数据来源」。
        """
        from app.llm.graphs.chatbot_nl2sql_data_source import (
            Nl2sqlDataSourceFacts,
            build_data_source_section,
        )

        plan = Nl2sqlAnalysisStreamPlan.from_state_dict(state.get("nl2sql_analysis_stream_plan"))
        state["nl2sql_analysis_stream_plan"] = None
        if plan is None:
            answer = (state.get("answer_text") or "").strip()
            if answer:
                yield {"type": "delta", "delta": answer}
            if persist_mode == "success":
                await self._fill_suggested_questions(state, req, answer)
                self._persist_success(state, req, answer, is_partial=False, terminate_reason=None)
            yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
            return

        table_block = build_nl2sql_program_table_block(plan)
        shown_n = count_markdown_table_data_rows(table_block)
        if shown_n <= 0:
            shown_n = int(plan.analysis_prompt_row_count or 0) or len(plan.display_rows)
        ds_section = build_data_source_section(
            Nl2sqlDataSourceFacts.from_dict(plan.data_source_facts)
        )

        summary_q: asyncio.Queue[str | None] = asyncio.Queue()
        insight_q: asyncio.Queue[str | None] = asyncio.Queue()
        demux_error: list[BaseException] = []

        async def _demux_llm() -> None:
            hold = ""
            phase = "summary"
            try:
                async for delta in iter_analysis_llm_deltas(
                    self._llm,
                    system=plan.system,
                    user_content=plan.user_content,
                ):
                    if not isinstance(delta, str) or not delta:
                        continue
                    if phase == "insight":
                        await insight_q.put(delta)
                        continue
                    hold += delta
                    idx = hold.find(NL2SQL_INSIGHT_MARKER)
                    if idx >= 0:
                        before = hold[:idx]
                        after = hold[idx + len(NL2SQL_INSIGHT_MARKER) :]
                        if before:
                            await summary_q.put(before)
                        await summary_q.put(None)
                        phase = "insight"
                        hold = ""
                        if after:
                            await insight_q.put(after)
                        continue
                    safe, hold = holdback_partial_marker(hold, NL2SQL_INSIGHT_MARKER)
                    if safe:
                        await summary_q.put(safe)
            except Exception as exc:  # noqa: BLE001
                demux_error.append(exc)
                logger.warning("chatbot.nl2sql_analysis stream failed", exc_info=True)
            finally:
                if phase == "summary":
                    if hold:
                        await summary_q.put(hold)
                    await summary_q.put(None)
                await insight_q.put(None)

        demux_task = asyncio.create_task(_demux_llm())
        summary_parts: List[str] = []
        insight_parts: List[str] = []
        table_emitted = False
        ds_emitted = False
        cancelled = False

        async def _persist_and_finish(answer: str, *, is_partial: bool) -> Dict[str, Any]:
            extra = ""
            if not is_partial:
                extra = self._maybe_similar_cases_extra(state)
                state["similar_cases_appended"] = bool(extra)
            full = (answer + extra).strip() if extra else answer
            state["answer_text"] = full
            if is_partial:
                self._persist_disconnect(state, req, full)
                state["status"] = "aborted"
                state["terminate_reason"] = "user_cancelled"
            elif persist_mode == "success":
                await self._fill_suggested_questions(state, req, full)
                self._persist_success(state, req, full, is_partial=False, terminate_reason=None)
            else:
                await self._fill_suggested_questions(state, req, full)
                if full:
                    rc_list = state.get("rag_citations")
                    rag_kw = [x for x in rc_list if isinstance(x, dict)] if isinstance(rc_list, list) else None
                    self._conv.append_assistant_message(
                        req.user_id,
                        req.session_id,
                        full,
                        rag_citations=rag_kw,
                        meta=self._assistant_persist_meta(state),
                    )
                state["status"] = "answered"
            return {"extra": extra, "full": full}

        def _clean_prose(text: str) -> str:
            return strip_markdown_tables(
                strip_sql_fences_from_analysis(
                    strip_nl2sql_analysis_section_headings((text or "").strip())
                )
            )

        def _current_answer(*, include_table: bool, include_ds: bool) -> str:
            summary = align_nl2sql_shown_count_claims(
                _clean_prose("".join(summary_parts)), shown_row_count=shown_n
            )
            insight = align_nl2sql_shown_count_claims(
                _clean_prose("".join(insight_parts)), shown_row_count=shown_n
            )
            return assemble_nl2sql_decoupled_answer(
                summary=summary,
                table_block=table_block if include_table else "",
                insight=insight,
                data_source_section=ds_section if include_ds else "",
            )

        # 1) 真流式概括
        while True:
            if await self._is_cancelled(req, stream_id, cancel_checker):
                cancelled = True
                demux_task.cancel()
                break
            item = await summary_q.get()
            if item is None:
                break
            summary_parts.append(item)
            yield {"type": "delta", "delta": item}

        if cancelled:
            partial = _current_answer(include_table=bool(table_block), include_ds=False)
            await _persist_and_finish(partial, is_partial=True)
            yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
            return

        # 2) 假流式推表；LLM 解读继续在 insight_q 缓冲（并行）
        if table_block:
            prefix = "\n\n" if summary_parts else ""
            first_chunk = True
            async for chunk in iter_fake_stream_chunks(table_block):
                if await self._is_cancelled(req, stream_id, cancel_checker):
                    cancelled = True
                    demux_task.cancel()
                    break
                piece = (prefix + chunk) if first_chunk else chunk
                first_chunk = False
                prefix = ""
                table_emitted = True
                yield {"type": "delta", "delta": piece}
            if not cancelled and not table_emitted:
                yield {"type": "delta", "delta": (prefix + table_block)}
                table_emitted = True

        if cancelled:
            partial = _current_answer(include_table=table_emitted or bool(table_block), include_ds=False)
            await _persist_and_finish(partial, is_partial=True)
            yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
            return

        # 3) 真流式解读（表推送期间已在队列中缓冲的部分会立即放出）
        insight_prefix_pending = True
        while True:
            if await self._is_cancelled(req, stream_id, cancel_checker):
                cancelled = True
                demux_task.cancel()
                break
            item = await insight_q.get()
            if item is None:
                break
            insight_parts.append(item)
            if insight_prefix_pending:
                yield {"type": "delta", "delta": "\n\n" + item}
                insight_prefix_pending = False
            else:
                yield {"type": "delta", "delta": item}

        if not demux_task.done():
            try:
                await demux_task
            except asyncio.CancelledError:
                pass

        if cancelled:
            partial = _current_answer(include_table=True, include_ds=False)
            await _persist_and_finish(partial, is_partial=True)
            yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
            return

        # 定稿清洗后的最终正文（与 SSE 拼装一致，供落库）
        finalized = finalize_streamed_nl2sql_analysis(
            plan, "".join(summary_parts) + f"\n{NL2SQL_INSIGHT_MARKER}\n" + "".join(insight_parts)
        )
        state["nl2sql_analysis"] = finalized.analysis_meta

        # 4) 假流式数据来源（若 finalize 已含则按 ds_section 推，避免重复落库字段）
        if ds_section and "**数据来源**" not in ("".join(summary_parts) + "".join(insight_parts)):
            # 若前文已流式拼出的内容末尾需要分隔
            ds_prefix = "\n\n"
            first_ds = True
            async for chunk in iter_fake_stream_chunks(ds_section):
                if await self._is_cancelled(req, stream_id, cancel_checker):
                    cancelled = True
                    break
                piece = (ds_prefix + chunk) if first_ds else chunk
                first_ds = False
                ds_prefix = ""
                ds_emitted = True
                yield {"type": "delta", "delta": piece}
            if cancelled:
                # 数据来源推送中断：仍用 finalize 完整答案落库（含数据来源）
                await _persist_and_finish(finalized.answer_text, is_partial=True)
                yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}
                return

        answer = finalized.answer_text
        persist_info = await _persist_and_finish(answer, is_partial=False)
        extra = str(persist_info.get("extra") or "")
        if extra:
            yield {"type": "delta", "delta": extra}
        yield {"type": "finished", "meta": self._build_finished_meta(state, start_ts, stream_id)}

    async def _node_fault_case_gate(self, state: ChatbotGraphState) -> ChatbotGraphState:
        """锅炉/管材故障域判定 + 是否在本轮末尾追加相似案例（检索在 Runner 层执行）。"""
        inp = FaultCaseGateInput(
            similar_case_enabled=self._similar_case_enabled,
            fault_detect_enabled=self._fault_detect_enabled,
            fault_vision_enabled=self._fault_vision_enabled,
            fault_detect_mode=self._fault_detect_mode,
            fault_min_confidence=self._fault_min_confidence,
            intent_label=str(state.get("intent_label") or "kb_qa"),
            query=str(state.get("query") or ""),
            image_urls=[u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()],
            enable_fault_vision=state.get("enable_fault_vision"),
        )
        res = await run_fault_case_gate_decision(self._llm, inp)
        return {
            "need_similar_cases": res.need_similar_cases,
            "case_rag_query": res.case_rag_query if res.need_similar_cases else "",
            "fault_detect_sources": res.fault_detect_sources,
            "fault_detect_confidence": res.fault_detect_confidence,
        }

    async def _node_unsafe_guard(self, state: ChatbotGraphState) -> ChatbotGraphState:
        return {
            "answer_text": self._text_unsafe,
            "status": "answered",
            "terminate_reason": "unsafe_guard",
        }

    async def _node_handoff_human(self, state: ChatbotGraphState) -> ChatbotGraphState:
        return {
            "answer_text": self._text_handoff,
            "status": "answered",
            "terminate_reason": "handoff_human",
        }

    async def _node_smalltalk_generate(self, state: ChatbotGraphState) -> ChatbotGraphState:
        return {
            "answer_text": self._text_smalltalk,
            "status": "answered",
            "terminate_reason": "smalltalk",
        }

    async def _node_select_rag_engine(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # 防御性兜底：
        # 配置值异常时强制回落 hybrid，避免因配置错误导致全链路不可用。
        engine = self._rag_mode if self._rag_mode in {"agentic", "hybrid"} else "hybrid"
        return {"rag_engine": engine}

    async def _node_rag_scope_resolve(self, state: ChatbotGraphState) -> ChatbotGraphState:
        """
        解析主 RAG namespace（仅 kb_qa 路径进入本节点）。
        结果写入 state；C-RAG 重试走 kb_rewrite_query → kb_retrieve，不再经过本节点，故 namespace 保持不变。
        """
        if state.get("rag_scope_reason"):
            return {}
        query = str(state.get("query") or "")
        hist = list(state.get("history_messages") or []) if state.get("enable_context", True) else []
        scope = resolve_rag_namespace(
            query,
            enabled=self._plant_kb_enabled,
            plant_kb_namespace=self._plant_kb_namespace,
            history_messages=hist,
            enable_context=bool(state.get("enable_context", True)),
            history_continuation=self._plant_kb_history_continuation,
            query_boost_name=self._plant_kb_query_boost or None,
            locale_markers=self._locale_markers,
        )
        logger.info(
            "chatbot.rag_scope namespace=%s reason=%s query_len=%s",
            scope.rag_namespace,
            scope.rag_scope_reason,
            len(query),
        )
        return {
            "rag_namespace": scope.rag_namespace,
            "rag_scope_reason": scope.rag_scope_reason,
            "rag_scope_fallback": False,
            "rag_query_boost": scope.query_boost,
        }

    async def _retrieve_kb_payload(
        self,
        rag_query: str,
        *,
        engine: str,
        rag_namespace: str | None,
        user_id: str | None = None,
        session_id: str | None = None,
    ) -> tuple[List[str], List[Dict[str, Any]], str]:
        """执行主 RAG 召回；返回 snippets、citations、实际使用的 engine。"""
        snippets: List[str] = []
        citations: List[Dict[str, Any]] = []
        graph_active = bool(
            get_app_config().rag.graph.enabled and getattr(self._hybrid_rag, "_graph_query", None) is not None
        )
        effective_engine = engine
        exclude_ns = list(get_chatbot_retrieve_exclude_namespaces())
        try:
            if engine == "agentic":
                ctx = RAGContext(
                    user_id=user_id,
                    session_id=session_id,
                    scene="chatbot",
                )
                res = await self._agentic_rag.retrieve(
                    query=rag_query,
                    ctx=ctx,
                    mode=RAGMode.AGENTIC,
                    namespace=rag_namespace,
                    exclude_namespaces=exclude_ns,
                )
                chunks = list(res.chunks) if res.chunks else self._rag.retrieve_chunks(
                    rag_query,
                    scene="chatbot",
                    namespace=rag_namespace,
                    exclude_namespaces=exclude_ns,
                )
                # Agentic 路径亦剔除 NL2SQL 三库，避免占满专业问答引用位
                snippets, citations = chunks_to_rag_context(chunks)
            elif not graph_active:
                chunks = self._rag.retrieve_chunks(
                    rag_query,
                    scene="chatbot",
                    namespace=rag_namespace,
                    exclude_namespaces=exclude_ns,
                )
                snippets, citations = chunks_to_rag_context(chunks)
            else:
                chunks = self._rag.retrieve_chunks(
                    rag_query,
                    scene="chatbot",
                    namespace=rag_namespace,
                    exclude_namespaces=exclude_ns,
                )
                snippets, citations = chunks_to_rag_context(chunks)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "kb_retrieve failed on engine=%s ns=%s fallback=%s err=%s",
                engine,
                rag_namespace,
                self._rag_fallback,
                exc,
            )
            if engine != self._rag_fallback and self._rag_fallback == "hybrid":
                effective_engine = "hybrid"
                graph_active = bool(
                    get_app_config().rag.graph.enabled
                    and getattr(self._hybrid_rag, "_graph_query", None) is not None
                )
                if not graph_active:
                    chunks = self._rag.retrieve_chunks(
                        rag_query,
                        scene="chatbot",
                        namespace=rag_namespace,
                        exclude_namespaces=exclude_ns,
                    )
                    snippets, citations = chunks_to_rag_context(chunks)
                else:
                    chunks = self._rag.retrieve_chunks(
                        rag_query,
                        scene="chatbot",
                        namespace=rag_namespace,
                        exclude_namespaces=exclude_ns,
                    )
                    snippets, citations = chunks_to_rag_context(chunks)
        return snippets, citations, effective_engine

    async def _node_kb_retrieve(self, state: ChatbotGraphState) -> ChatbotGraphState:
        query = str(state.get("query") or "")
        hist = list(state.get("history_messages") or [])
        enable_ctx = bool(state.get("enable_context", True))

        slot_bullets: List[str] = []
        if self._anaphora_slots_enabled:
            slots = get_anaphora_slots(state["user_id"], state["session_id"])
            slot_bullets = slot_bullets_list(slots)

        rule = classify_anaphora_rules(
            query,
            hist,
            enable_context=enable_ctx,
            config_path=self._anaphora_config_path,
        )
        final_type, src = rule.anaphora_type, "rule"
        if self._anaphora_llm_gate:
            final_type, src = await maybe_apply_coref_llm(
                self._llm,
                user_id=state["user_id"],
                session_id=state["session_id"],
                query=query,
                history_messages=hist,
                rule=rule,
                enable_context=enable_ctx,
                llm_gate_enabled=True,
                config_path=self._anaphora_config_path,
                model_name=self._anaphora_llm_model,
                timeout_sec=self._anaphora_llm_timeout,
            )

        rag_query, _, eff_type = build_retrieval_query_with_anaphora(
            query,
            hist,
            enable_context=enable_ctx,
            fusion_enabled=self._anaphora_retrieval_fusion,
            fusion_max_chars=self._anaphora_fusion_max_chars,
            config_path=self._anaphora_config_path,
            anaphora_type=final_type,
            rule_result=rule,
        )
        anaphora_patch: ChatbotGraphState = {
            "anaphora_type": eff_type,
            "anaphora_rule_type": rule.anaphora_type,
            "anaphora_confidence": float(rule.confidence),
            "anaphora_score_gap": float(rule.score_gap),
            "anaphora_source": src,
            "anaphora_slot_bullets": list(slot_bullets),
        }
        if rag_query != query:
            logger.info(
                "chatbot.kb_retrieve retrieval_query_augmented anaphora=%s eff=%s src=%s query_len=%s rag_q_len=%s",
                rule.anaphora_type,
                eff_type,
                src,
                len(query),
                len(rag_query),
            )

        rag_namespace = state.get("rag_namespace")
        if rag_namespace:
            rag_query = augment_retrieval_query_for_plant_kb(
                rag_query,
                query_boost=state.get("rag_query_boost"),
            )

        if not state.get("enable_rag", True):
            return {
                "context_snippets": [],
                "used_rag": False,
                "retrieval_score": 0.0,
                "rag_citations": [],
                **anaphora_patch,
            }

        attempts = int(state.get("retrieval_attempts", 0)) + 1
        engine = str(state.get("rag_engine") or "hybrid")
        snippets, citations, engine = await self._retrieve_kb_payload(
            rag_query,
            engine=engine,
            rag_namespace=rag_namespace,
            user_id=state.get("user_id"),
            session_id=state.get("session_id"),
        )
        scope_fallback = False
        if (
            rag_namespace
            and self._plant_kb_fallback_on_empty
            and attempts == 1
            and not snippets
        ):
            logger.info(
                "chatbot.kb_retrieve plant_kb empty, fallback to all namespaces ns=%s",
                rag_namespace,
            )
            snippets, citations, engine = await self._retrieve_kb_payload(
                rag_query,
                engine=engine,
                rag_namespace=None,
                user_id=state.get("user_id"),
                session_id=state.get("session_id"),
            )
            scope_fallback = True

        # 轻量质量分（首版）：
        # 命中条数越多分越高。后续可以替换为“分数+覆盖率”混合评分，
        # 但请保持 retrieval_score 的 0~1 语义，避免路由阈值配置失效。
        score = min(1.0, float(len(snippets)) / 6.0) if snippets else 0.0
        return {
            "context_snippets": snippets,
            "rag_citations": citations,
            "used_rag": len(snippets) > 0,
            "retrieval_attempts": attempts,
            "retrieval_score": score,
            "rag_engine": engine,
            "rag_scope_fallback": scope_fallback or bool(state.get("rag_scope_fallback")),
            "status": "retrieved",
            **anaphora_patch,
        }

    async def _node_kb_quality_check(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # 当前节点不改写 state，质量判定在 route_after_quality_check 中执行。
        # 保留节点是为了未来扩展（如：证据一致性、冲突检测、合规打分）。
        return {}

    async def _node_kb_rewrite_query(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # C-RAG 查询改写：
        # 首版使用规则补强词（低风险、可解释），并限制最大长度，防止 prompt 膨胀。
        q = str(state.get("query") or "").strip()
        rewritten = f"{q} 具体流程 条件 限制 注意事项"
        rewritten = rewritten[: self._rewrite_max_len]
        return {"query": rewritten}

    async def _node_kb_build_messages(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # 统一 messages 构建顺序（请勿随意调整）：
        # 单条合并 system（模板 + RAG + 历史中的 system）-> 其余历史 -> 当前 user（文本/多模态）
        # 说明：Qwen 等 chat_template 仅允许首条为 system，连续两条 role=system 会报
        # TemplateError: System message must be at the beginning.
        #
        # 高分 FAQ 软直通（CHATBOT_FAQ_SOFT_DIRECT_*）：满足条件时不注入 history_messages，
        # 仅影响生成上下文；检索与 rag_citations 已在 kb_retrieve 完成。
        faq_decision = evaluate_faq_soft_direct(
            enabled=self._faq_soft_direct_enabled,
            min_score=self._faq_soft_direct_min_score,
            enable_rag=bool(state.get("enable_rag", True)),
            intent_label=str(state.get("intent_label") or "kb_qa"),
            anaphora_type=str(state.get("anaphora_type") or "none"),
            anaphora_rule_type=str(state.get("anaphora_rule_type") or "none"),
            query=str(state.get("query") or ""),
            rag_citations=list(state.get("rag_citations") or []),
            context_snippets=list(state.get("context_snippets") or []),
        )
        if faq_decision.active:
            top_cite = (list(state.get("rag_citations") or [{}])[0] or {}) if state.get("rag_citations") else {}
            logger.info(
                "chatbot.faq_soft_direct active reason=%s query_len=%s top_rerank_score=%s top_score=%s",
                faq_decision.reason,
                len(str(state.get("query") or "")),
                top_cite.get("rerank_score"),
                top_cite.get("score"),
            )

        system_chunks: List[str] = []
        sp = str(state.get("system_prompt") or "").strip()
        if sp:
            system_chunks.append(sp)
        anchor_block_out = ""
        snippets_for_llm = snippets_for_llm_generation(
            state.get("context_snippets") or [],
            soft_direct=faq_decision.active,
            snippet_top_n=self._faq_soft_direct_snippet_top_n,
        )
        # 软直通：不注入 history_messages；否则保持原有多轮上下文
        history_for_llm: List[Dict[str, Any]] = (
            [] if faq_decision.active else list(state.get("history_messages") or [])
        )
        query = str(state.get("query") or "")
        image_urls = [u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()]
        anaphora_type = str(state.get("anaphora_type") or "none")
        slot_bullets = state.get("anaphora_slot_bullets") or []

        def build_messages(hist: List[Dict[str, Any]], snippets: List[str]) -> List[Dict[str, Any]]:
            chunks = list(system_chunks)
            if self._anaphora_anchor_enabled and not faq_decision.active:
                anchor = build_dialogue_anchor_block(
                    hist,
                    query,
                    anaphora_type,
                    config_path=self._anaphora_config_path,
                    max_chars=self._anaphora_anchor_max_chars,
                    slot_bullets=slot_bullets,
                )
                if anchor:
                    chunks.append(anchor)
            if snippets:
                chunks.append(
                    format_rag_snippets_for_generation(
                        snippets,
                        soft_direct=faq_decision.active,
                        base_formatter=format_rag_snippets_system_block,
                    )
                )
            else:
                hint = (get_chatbot_business_profile().insufficient_evidence_hint or "").strip()
                if hint:
                    chunks.append(hint)
            return assemble_chatbot_llm_messages(
                system_chunks=chunks,
                history=hist,
                query=query,
                image_urls=image_urls,
            )

        # 先裁历史，再裁排序靠后的 RAG 片段；预算用中文安全 token 上界
        build_result = trim_history_and_build_chatbot_messages(
            history_for_llm,
            build_messages=build_messages,
            rag_snippets=list(snippets_for_llm),
            context_total_tokens=self._llm_context_total_tokens,
            requested_max_tokens=self._main_llm_max_tokens,
            slack_tokens=self._llm_completion_slack_tokens,
            trim_enabled=self._history_trim_enabled and bool(history_for_llm),
            min_keep=self._history_trim_min_keep,
        )
        if self._anaphora_anchor_enabled and not faq_decision.active:
            kept_hist = history_for_llm[build_result.history_dropped :]
            anchor = build_dialogue_anchor_block(
                kept_hist,
                query,
                anaphora_type,
                config_path=self._anaphora_config_path,
                max_chars=self._anaphora_anchor_max_chars,
                slot_bullets=slot_bullets,
            )
            if anchor:
                anchor_block_out = anchor
        out: ChatbotGraphState = {
            "llm_messages": build_result.messages,
            "llm_max_tokens": build_result.max_tokens,
            "history_trim_dropped": build_result.history_dropped,
            "faq_soft_direct": faq_decision.active,
            "faq_soft_direct_reason": faq_decision.reason,
        }
        if anchor_block_out:
            out["anaphora_anchor_block"] = anchor_block_out
        return out

    async def _node_clarify_build_response(self, state: ChatbotGraphState) -> ChatbotGraphState:
        # 首版澄清话术保持稳定输出，后续可替换为模板化/模型化澄清。
        answer = self._text_clarify
        return {"answer_text": answer, "status": "clarifying", "terminate_reason": "need_clarify"}

    async def _node_finalize(self, state: ChatbotGraphState) -> ChatbotGraphState:
        if state.get("status") not in {"clarifying", "failed"}:
            return {"status": "answered"}
        return {}

    def _route_by_intent(self, state: ChatbotGraphState) -> str:
        label = str(state.get("intent_label") or "kb_qa").lower()
        if label == "clarify":
            route = "clarify"
        elif label == "data_query":
            route = "data_query"
        elif label == "hybrid_qa":
            route = "hybrid_qa"
        elif label == "unsafe":
            route = "unsafe"
        elif label == "handoff_human":
            route = "handoff_human"
        elif label == "smalltalk":
            route = "smalltalk"
        else:
            route = "kb_qa"
        logger.info(
            "chatbot.route intent label=%s route=%s reason=%s conf=%s",
            label,
            route,
            state.get("intent_reason"),
            state.get("intent_confidence"),
        )
        return route

    def _route_after_quality_check(self, state: ChatbotGraphState) -> str:
        # 路由优先级（非常关键）：
        # 1) 关闭 RAG -> build（不走 C-RAG）
        # 2) 低分且可重试 -> retry
        # 3) 低分且预算耗尽 -> clarify（避免继续硬答）
        # 4) 其它 -> build
        if not state.get("enable_rag", True):
            logger.info(
                "chatbot.route quality enable_rag=false route=build attempts=%s score=%s min_score=%s crag_enabled=%s",
                state.get("retrieval_attempts"),
                state.get("retrieval_score"),
                self._min_score,
                self._crag_enabled,
            )
            return "build"
        score = float(state.get("retrieval_score", 0.0))
        attempts = int(state.get("retrieval_attempts", 0))
        if self._crag_enabled and score < self._min_score and attempts < self._max_attempts:
            route = "retry"
        elif score < self._min_score and attempts >= self._max_attempts:
            route = "clarify"
        else:
            route = "build"
        logger.info(
            "chatbot.route quality route=%s attempts=%s score=%.3f min_score=%.3f max_attempts=%s snippets=%s rag_engine=%s",
            route,
            attempts,
            score,
            self._min_score,
            self._max_attempts,
            len(state.get("context_snippets") or []),
            state.get("rag_engine"),
        )
        return route

    @staticmethod
    def _assistant_persist_meta(state: ChatbotGraphState) -> dict[str, Any] | None:
        """落库用消息 meta（目前仅 intent_label，供历史接口与 finished.meta 对齐）。"""
        label = state.get("intent_label")
        if label is None:
            return None
        s = str(label).strip()
        return {"intent_label": s} if s else None

    def _persist_success(
        self,
        state: ChatbotGraphState,
        req: ChatRequest,
        answer: str,
        is_partial: bool,
        terminate_reason: Optional[str],
    ) -> None:
        # 成功路径落库：固定先 user 再 assistant，保持会话顺序稳定。
        # 注意：partial 也走 assistant 落库，但会加 [partial] 前缀。
        self._conv.append_user_message(
            req.user_id,
            req.session_id,
            build_user_message_with_images(
                req.query,
                req.image_urls,
                original_image_urls=[u for u in (state.get("original_image_urls") or []) if isinstance(u, str) and u.strip()],
                processed_image_urls=[u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()],
            ),
        )
        if answer:
            content = answer if not is_partial else f"[partial] {answer}"
            rc_list = state.get("rag_citations")
            rag_kw: list[dict[str, Any]] | None = (
                [x for x in rc_list if isinstance(x, dict)] if isinstance(rc_list, list) else None
            )
            self._conv.append_assistant_message(
                req.user_id,
                req.session_id,
                content,
                rag_citations=rag_kw,
                meta=self._assistant_persist_meta(state),
            )
            if (
                not is_partial
                and self._anaphora_slots_enabled
                and (answer or "").strip()
                and not state.get("used_nl2sql")
            ):
                try:
                    update_anaphora_slots_after_assistant(
                        req.user_id,
                        req.session_id,
                        answer,
                        last_user_anaphora_type=(str(state.get("anaphora_type") or "").strip() or None),
                        max_bullets=self._anaphora_slots_max_bullets,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("anaphora slots update failed: %s", exc)
            if not is_partial and self._outline_store is not None and self._outline_store.enabled:
                self._schedule_outline_index(req.user_id, req.session_id, content)
        state["answer_text"] = answer
        state["is_partial"] = is_partial
        state["terminate_reason"] = terminate_reason
        state["status"] = "aborted" if is_partial else "answered"

    def _schedule_outline_index(self, user_id: str, session_id: str, answer_text: str) -> None:
        if self._outline_store is None:
            return
        history = self._conv.get_recent_history(user_id, session_id, limit=1)
        if not history:
            return
        last = history[-1]
        role = str(last.get("role", ""))
        content = str(last.get("content", ""))
        if role != "assistant" or not content:
            return
        message_id = build_conversation_message_id(user_id, session_id, role, content, last.get("ts"))
        try:
            asyncio.create_task(
                self._outline_store.save_outline(
                    user_id=user_id,
                    session_id=session_id,
                    assistant_message_id=message_id,
                    answer_text=answer_text,
                )
            )
        except Exception:
            pass

    def _persist_failure(self, state: ChatbotGraphState, req: ChatRequest) -> None:
        # 失败时仍写 user，保证会话线完整；assistant 不写入。
        self._conv.append_user_message(
            req.user_id,
            req.session_id,
            build_user_message_with_images(
                req.query,
                req.image_urls,
                original_image_urls=[u for u in (state.get("original_image_urls") or []) if isinstance(u, str) and u.strip()],
                processed_image_urls=[u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()],
            ),
        )

    def _persist_disconnect(self, state: ChatbotGraphState, req: ChatRequest, partial: str) -> None:
        self._conv.append_user_message(
            req.user_id,
            req.session_id,
            build_user_message_with_images(
                req.query,
                req.image_urls,
                original_image_urls=[u for u in (state.get("original_image_urls") or []) if isinstance(u, str) and u.strip()],
                processed_image_urls=[u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()],
            ),
        )
        if self._persist_partial and partial:
            rc_list = state.get("rag_citations")
            rag_kw: list[dict[str, Any]] | None = (
                [x for x in rc_list if isinstance(x, dict)] if isinstance(rc_list, list) else None
            )
            self._conv.append_assistant_message(
                req.user_id,
                req.session_id,
                f"[partial] {partial}",
                rag_citations=rag_kw,
                meta=self._assistant_persist_meta(state),
            )

    async def _fill_suggested_questions(self, state: ChatbotGraphState, req: ChatRequest, answer_text: str) -> None:
        if state.get("suggested_questions"):
            return
        if not self._suggested_questions_enabled:
            state["suggested_questions"] = []
            return
        if state.get("intent_label") == "data_query":
            state["suggested_questions"] = []
            return
        sq = await build_suggested_questions(
            query=req.query,
            answer=answer_text,
            context_snippets=list(state.get("context_snippets") or []),
            intent_label=str(state.get("intent_label") or "kb_qa"),
            llm_client=self._llm,
            max_total=self._suggested_questions_max,
        )
        state["suggested_questions"] = sq

    def _build_finished_meta(self, state: ChatbotGraphState, start_ts: float, stream_id: str | None = None) -> Dict[str, Any]:
        # 结束 meta 同时服务于：
        # 1) SSE 最后一帧给前端；
        # 2) LangSmith outputs 聚合。
        # 字段名应尽量保持稳定，避免下游解析兼容性问题。
        is_pure_data_query = state.get("intent_label") == "data_query"
        suggested = [] if is_pure_data_query else list(state.get("suggested_questions") or [])
        # kb_qa / hybrid_qa / data_query 均可下发知识引用；统一过滤 NL2SQL 三库 namespace。
        # data_query 若图内未做知识检索则仍为空列表。
        from app.rag.original_preview import enrich_rag_citations_with_preview

        citations = enrich_rag_citations_with_preview(
            filter_rag_citation_dicts(list(state.get("rag_citations") or []))
        )
        used_nl2sql = bool(state.get("used_nl2sql", False))
        nl2sql_failed = bool(state.get("nl2sql_failed", False))
        # nl2sql_sql 是否为空已由 CHATBOT_EXPOSE_NL2SQL_SQL_IN_META 在 nl2sql_answer 写入时决定；
        # 此处不再二次门控。正文 SQL 剥离见 strip_sql_fences_from_analysis。
        nl2sql_sql_meta: str | None
        if used_nl2sql:
            nl2sql_sql_meta = (state.get("nl2sql_sql") or "") or None
            if nl2sql_failed and not (state.get("nl2sql_sql") or "").strip():
                nl2sql_sql_meta = None
        else:
            nl2sql_sql_meta = None
        return {
            "used_rag": bool(state.get("used_rag", False)),
            "intent_label": state.get("intent_label"),
            "retrieval_attempts": int(state.get("retrieval_attempts", 0)),
            "rag_engine": state.get("rag_engine"),
            "rag_namespace": state.get("rag_namespace"),
            "rag_scope_reason": state.get("rag_scope_reason"),
            "rag_scope_fallback": bool(state.get("rag_scope_fallback")),
            "faq_soft_direct": bool(state.get("faq_soft_direct", False)),
            "faq_soft_direct_reason": str(state.get("faq_soft_direct_reason") or ""),
            "history_trim_dropped": int(state.get("history_trim_dropped") or 0),
            "status": state.get("status"),
            "duration_ms": int((time.perf_counter() - start_ts) * 1000),
            "terminate_reason": state.get("terminate_reason"),
            "is_partial": bool(state.get("is_partial", False)),
            "similar_cases_appended": bool(state.get("similar_cases_appended")),
            "similar_case_namespace": self._similar_case_namespace if state.get("similar_cases_appended") else None,
            "fault_detect_sources": list(state.get("fault_detect_sources") or []),
            "fault_detect_confidence": float(state.get("fault_detect_confidence") or 0.0),
            "need_similar_cases": bool(state.get("need_similar_cases")),
            "used_nl2sql": used_nl2sql,
            "nl2sql_failed": nl2sql_failed if used_nl2sql else None,
            "nl2sql_error_code": (state.get("nl2sql_error_code") or None) if nl2sql_failed else None,
            "nl2sql_sql": nl2sql_sql_meta,
            "nl2sql_analysis": (state.get("nl2sql_analysis") if used_nl2sql else None),
            "nl2sql_library_source": (state.get("nl2sql_library_source") if used_nl2sql else None),
            "nl2sql_period_deterministic": (
                state.get("nl2sql_period_deterministic") if used_nl2sql else None
            ),
            "nl2sql_ops_routed": (bool(state.get("nl2sql_ops_routed")) if used_nl2sql else None),
            "suggested_questions": suggested,
            "rag_citations": citations,
            "hybrid_degraded": state.get("hybrid_degraded") or None,
            "processed_image_urls": [u for u in (state.get("image_urls") or []) if isinstance(u, str) and u.strip()],
            "original_image_urls": [u for u in (state.get("original_image_urls") or []) if isinstance(u, str) and u.strip()],
            "stream_id": stream_id,
            "request_id": state.get("trace_request_id"),
            **self._anaphora_meta_extras(state),
        }

    def _anaphora_meta_extras(self, state: ChatbotGraphState) -> Dict[str, Any]:
        if not self._anaphora_expose_meta:
            return {}
        ab = state.get("anaphora_anchor_block") or ""
        return {
            "anaphora_type": state.get("anaphora_type"),
            "anaphora_rule_type": state.get("anaphora_rule_type"),
            "anaphora_confidence": state.get("anaphora_confidence"),
            "anaphora_source": state.get("anaphora_source"),
            "anaphora_anchor_block_len": len(ab) if isinstance(ab, str) else 0,
        }

    async def _is_cancelled(self, req: ChatRequest, stream_id: str | None, cancel_checker: Any | None) -> bool:
        if not stream_id or cancel_checker is None:
            return False
        try:
            return bool(await cancel_checker(req.user_id, req.session_id, stream_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("cancel checker failed stream_id=%s err=%s", stream_id, exc)
            return False
