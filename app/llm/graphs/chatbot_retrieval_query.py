"""
智能客服：指代类短句的检索 query 增强（与会话历史尾部融合，§4.1 P0）。

与 `build_retrieval_query_with_anaphora` / `format_rag_snippets_system_block` 对齐 LangGraph 与 Legacy。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from app.llm.graphs.chatbot_anaphora_config import get_anaphora_runtime_config
from app.llm.graphs.chatbot_anaphora_detect import AnaphoraRuleResult, classify_anaphora_rules, should_fuse_retrieval_for_type
from app.llm.graphs.chatbot_anaphora_types import AnaphoraType
from app.services.chatbot_image_utils import strip_image_block_from_history

_MAX_USER_TAIL = 520
_MAX_ASSISTANT_TAIL = 900
_DEFAULT_TOTAL_RAG_QUERY = 2800


def is_confirmation_short_query(query: str) -> bool:
    """
    极短追问 / 元话语确认：命中则尝试用「上轮 user + assistant」增强检索 query。
    （保留兼容单测与旧日志口径；与规则层 meta_confirm 判定大体一致。）
    """
    q = (query or "").strip().replace(" ", "").replace("\n", "")
    if len(q) > 36:
        return False
    if len(q) <= 2:
        return False
    patterns = (
        "确定吗",
        "您确定吗",
        "你确定吗",
        "确定么",
        "确定嘛",
        "真的吗",
        "真吗",
        "靠谱吗",
        "有依据吗",
        "对吗",
        "对不对",
        "是不是",
        "肯定吗",
        "没错吧",
        "是吧",
    )
    if any(p in q for p in patterns):
        return True
    if re.search(r"^(你|您)?确定[吗嘛么]?[?？]?$", query.strip()):
        return True
    if len(q) <= 10 and "确定" in q:
        return True
    return False


def _last_user_and_assistant_texts(history_messages: List[Dict[str, Any]]) -> tuple[str, str]:
    """从会话尾部取最近一条 assistant 与最近一条 user 的纯文本（去图片块）。"""
    last_u, last_a = "", ""
    for m in reversed(history_messages or []):
        role = str(m.get("role", "") or "").lower()
        raw = m.get("content", "")
        text = raw if isinstance(raw, str) else str(raw or "")
        plain = strip_image_block_from_history(text).strip()
        if not plain:
            continue
        if role == "assistant" and not last_a:
            last_a = plain
        elif role == "user" and not last_u:
            last_u = plain
        if last_u and last_a:
            break
    return last_u, last_a


def build_retrieval_query_with_anaphora(
    query: str,
    history_messages: List[Dict[str, Any]] | None,
    *,
    enable_context: bool = True,
    fusion_enabled: bool = True,
    fusion_max_chars: int | None = None,
    config_path: str | None = None,
    anaphora_type: str | None = None,
    rule_result: AnaphoraRuleResult | None = None,
) -> tuple[str, AnaphoraRuleResult, str]:
    """
    :return: (rag_query, rule_result, effective_anaphora_type 用于融合与日志)
    effective 优先使用显式传入的 anaphora_type（如 P3 回写）。
    """
    q = (query or "").strip()
    hist = list(history_messages or [])
    rr = rule_result or classify_anaphora_rules(q, hist, enable_context=enable_context, config_path=config_path)
    eff = (anaphora_type or rr.anaphora_type or AnaphoraType.NONE.value).strip()
    arc = get_anaphora_runtime_config(config_path)
    cap = int(fusion_max_chars) if fusion_max_chars is not None else _DEFAULT_TOTAL_RAG_QUERY
    cap = max(500, cap)

    if not fusion_enabled or not enable_context or not hist:
        return q, rr, eff
    if eff == AnaphoraType.NONE.value or not should_fuse_retrieval_for_type(eff, arc):
        return q, rr, eff

    u_tail, a_tail = _last_user_and_assistant_texts(hist)
    if not u_tail and not a_tail:
        return q, rr, eff
    u_show = u_tail[:_MAX_USER_TAIL] if u_tail else "（无文本）"
    a_show = a_tail[:_MAX_ASSISTANT_TAIL] if a_tail else "（无文本）"
    fused = (
        "【检索会话衔接】以下摘取自上一轮对话，用于召回与本轮短追问相关的知识，非用户本轮原话全文。\n"
        f"【指代类型】{eff}\n"
        f"上轮用户：{u_show}\n"
        f"上轮助手：{a_show}\n"
        f"【本轮用户原话】{q}"
    )
    if len(fused) > cap:
        fused = fused[:cap]
    return fused, rr, eff


def build_retrieval_query_for_chatbot(
    query: str,
    history_messages: List[Dict[str, Any]] | None,
    **kwargs: Any,
) -> str:
    """
    默认返回原 query；§3.2 中 P0 为「是」的类型且历史非空时，拼接「上轮 user + assistant」摘要供向量/混合检索。

    接受可选关键字参数，与 `build_retrieval_query_with_anaphora` 对齐（供 Legacy / 图内统一调用）。
    """
    rag_q, _, _ = build_retrieval_query_with_anaphora(query, history_messages, **kwargs)
    return rag_q


def _snippets_use_numbered_ref_format(context_snippets: List[str]) -> bool:
    """是否已为 ``[n] 《文档名》`` 编号块（与 ``chunks_to_numbered_llm_snippets`` 输出一致）。"""
    for s in context_snippets or []:
        t = str(s).strip()
        if not t:
            continue
        return t.startswith("[") and "]" in t[:8]
    return False


_RETRIEVAL_META_FORBID = (
    "禁止输出任何检索过程/缺口说明（含同义改写与「注：」尾巴），例如："
    "「没有检索到」「本轮未检索到」「知识库本轮暂无/未检索到」「未检索到相关条文」"
    "「未检索到…特定区分/直接描述」「无知识片段」「请完善知识库」「检索未命中」；"
    "缺口点直接用通识写入正文，不要交代检索成败。"
)


def format_rag_snippets_system_block(context_snippets: List[str]) -> str:
    """
    与 `ChatbotLangGraphRunner._node_kb_build_messages` / legacy `_build_llm_messages` 对齐的
    「知识片段」system 段全文（含对「确定吗」类短句的硬性说明）。

    对齐 zajt：片段为事实锚点而非答题边界；须按问句全覆盖并用领域通识补齐缺口。
    禁止编造项由 domain 的 ``rag_snippet_granularity_forbid`` 约束。
    """
    from app.llm.graphs.chatbot_business_profile import get_chatbot_business_profile

    profile = get_chatbot_business_profile()
    is_subsidence = str(getattr(profile, "domain", "") or "").strip().lower() == "subsidence"
    blocks = [str(c).strip() for c in (context_snippets or []) if str(c).strip()]
    numbered = _snippets_use_numbered_ref_format(blocks)
    forbid = (
        profile.rag_snippet_granularity_forbid
        or (
            "测点读数、行政区或站点清单、未给出的规范条款编号"
            if is_subsidence
            else "未列出的故障类型、设备条目、未给出的规程条款编号或厂内测点数据"
        )
    ).strip()
    domain_skill = (
        "地面沉降监测与防控"
        if is_subsidence
        else "锅炉/四管"
    )
    cover_example = (
        "例如问「某行政区近期沉降偏大原因」而片段仅有「地面沉降成因」时：以片段写已覆盖部分并标 [n]，"
        "同时用地面沉降通识补齐「行政区/近期」等限定与必要区分，使整题被答全"
        if is_subsidence
        else "例如问「低压低温再热器」而片段仅有「低温再热器」时：以片段写已覆盖部分并标 [n]，"
        "同时用锅炉/四管通识补齐「低压」含义及必要区分，使整题被答全"
    )
    extend_hint = (
        "充分说明机理、适用条件与防控含义，通识写成完整段落（不要只补半句）"
        if is_subsidence
        else "充分说明机理、适用条件与排查含义，通识写成完整段落（不要只补半句）"
    )
    query_cover_rule = (
        "【问句全覆盖·通识补齐】必须按用户问句的完整对象与全部限定词作答，不得把回答收窄成片段中的近邻/上位主题"
        f"（{cover_example}）。"
        "片段已覆盖处也要把机理与限定关系写清楚，不要只复述一两句就结束；"
        f"通识补充直接写入正文并写成完整说明，不得伪装成库内条文；禁止编造或冒充库内依据的：{forbid}。"
        f"{_RETRIEVAL_META_FORBID}"
    )
    if numbered:
        ctx = "\n\n".join(blocks)
        intro = (
            "以下为带编号的检索知识片段（方括号内数字 n 与片段标题 ``[n]`` 一一对应；"
            "列表顺序仅为检索结果顺序，与用户所指会话中的小节、主题或「第N点」均无对应关系，"
            "禁止用片段顺序顶替会话内容）。"
            f"片段是事实锚点而非答题边界：未覆盖的问句要点须结合{domain_skill}通用专业能力补齐并充分展开。"
        )
        cite_rule = (
            "【片段引用标注】凡直接复述或改写片段中的现象、数据、条文、处置步骤，且与某一 [n] 片段内容一一对应时，"
            "须在相关句子或条目末标注 [n]（不同条目可标不同编号）。"
            "纯综合归纳、过渡句、通用安全提醒、以及未对应某一 [n] 的机理/建议/限定词补充可不标；"
            "但不得将未标注 [n] 的表述写成片段原文或规程条文。"
            "禁止编造未列出的文档名或 http 链接；链接由系统另行提供，正文中只需标注 [n]。"
        )
        granularity_rule = (
            "【宽泛问题作答粒度】若用户问题较宽（如「常见…有哪些」「概述」「列举」「分别说明」等），且下列有多条编号片段："
            "须先按下列片段逐条覆盖已被使用的要点——每条被使用的片段尽量单独成节（标题可取该片段主题或《文档名》），"
            "节内来自该片段的现象/原因/措施句末标对应 [n]；"
            f"覆盖片段要点之后，须基于{domain_skill}通用能力做{extend_hint}，直接写入正文，"
            "不得把补充内容写成库内条文；"
            "禁止输出「分析/通用经验」「通用经验」「通用经验，非本厂知识库条文」作为章节标题、小节标题或行内标签；"
            f"{_RETRIEVAL_META_FORBID}"
            "若用户问题较窄且只命中单条片段，仍须覆盖问句全称与限定，标好 [n]，并用通识把片段缺口与适用条件写完整。"
        )
    else:
        ctx = "\n".join(f"- {c}" for c in blocks)
        intro = (
            "以下为检索得到的知识片段（列表顺序仅为检索结果顺序，与用户所指会话中的小节、主题或「第N点」"
            "均无对应关系，禁止用片段顺序顶替会话内容）。"
            "以片段为事实锚点，须结合通识补齐问句未覆盖点，并充分说明机理与限定，直接写入正文；"
            "禁止输出「分析/通用经验」作为章节标题或标签。"
        )
        cite_rule = ""
        granularity_rule = ""
    common = (
        "用户泛指上文（如「上述现场排查/检修建议」）时，"
        "请先在对话历史中按语义对齐助手较近一轮的相关段落再展开；仅当用户明确说「第N点/条」时再对齐编号。"
        "再以片段补充条文或机理，并可在片段之上做完整分析与通识补齐（写成自然段，不要只补半句）。"
        "当用户本轮仅为「确定吗」「真的吗」「靠谱吗」「有依据吗」「你确定吗」「您确定吗」等极短追问时，"
        "须先复述并回应对话历史中**紧邻的上一轮** assistant 的主要结论与依据，再引用下述片段作补充；"
        "不得以「请明确指代」「没有具体上下文」「请说明指什么」等话术敷衍回避。"
    )
    parts = [intro, query_cover_rule, cite_rule, granularity_rule if numbered else "", common, ctx]
    return "\n".join(p for p in parts if p)
