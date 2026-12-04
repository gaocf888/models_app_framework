# -*- coding: utf-8 -*-
"""基于最新成果报告生成项目验收汇报PPT（验收视角 + 版式优化）。"""
from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT.parent / "_assets"
OUT = ROOT / (
    "北京市地面沉降监测系统运行（2026年）—基于AI大模型的地面沉降数据智能分析与运维能力提升项目验收汇报.pptx"
)

C_DARK = RGBColor(0x0F, 0x2B, 0x4C)
C_PRIMARY = RGBColor(0x1A, 0x56, 0x8A)
C_ACCENT = RGBColor(0x2E, 0x7D, 0x6F)
C_LIGHT = RGBColor(0xF4, 0xF7, 0xFA)
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
C_TEXT = RGBColor(0x1F, 0x29, 0x37)
C_MUTED = RGBColor(0x4B, 0x55, 0x63)
C_LINE = RGBColor(0xD0, 0xD7, 0xDE)
C_SOFT = RGBColor(0xE8, 0xF0, 0xF7)
C_OK = RGBColor(0x1B, 0x7A, 0x5A)


def _set_run(run, *, size=14, bold=False, color=C_TEXT, font="微软雅黑"):
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = font
    try:
        run._r.rPr.rFonts.set(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}eastAsia", font
        )
    except Exception:
        pass


def add_bg(slide, color=C_LIGHT):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()
    spTree = slide.shapes._spTree
    sp = shape._element
    spTree.remove(sp)
    spTree.insert(2, sp)


def add_topbar(slide, title: str, subtitle: str | None = None):
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(0.95))
    bar.fill.solid()
    bar.fill.fore_color.rgb = C_DARK
    bar.line.fill.background()
    accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(0.95), Inches(13.333), Inches(0.06))
    accent.fill.solid()
    accent.fill.fore_color.rgb = C_ACCENT
    accent.line.fill.background()
    box = slide.shapes.add_textbox(Inches(0.45), Inches(0.18), Inches(12.4), Inches(0.7))
    tf = box.text_frame
    tf.word_wrap = True
    run = tf.paragraphs[0].add_run()
    run.text = title
    _set_run(run, size=24, bold=True, color=C_WHITE)
    if subtitle:
        p2 = tf.add_paragraph()
        r2 = p2.add_run()
        r2.text = subtitle
        _set_run(r2, size=12, color=RGBColor(0xC7, 0xD2, 0xDE))


def add_footer(slide, page: int, total: int):
    line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.4), Inches(7.15), Inches(12.5), Inches(0.015))
    line.fill.solid()
    line.fill.fore_color.rgb = C_LINE
    line.line.fill.background()
    box = slide.shapes.add_textbox(Inches(0.4), Inches(7.2), Inches(9.5), Inches(0.3))
    run = box.text_frame.paragraphs[0].add_run()
    run.text = "北京市地质环境监测所  |  北京深启科技有限公司  |  项目验收汇报"
    _set_run(run, size=10, color=C_MUTED)
    num = slide.shapes.add_textbox(Inches(11.3), Inches(7.2), Inches(1.6), Inches(0.3))
    p2 = num.text_frame.paragraphs[0]
    p2.alignment = PP_ALIGN.RIGHT
    r2 = p2.add_run()
    r2.text = f"{page} / {total}"
    _set_run(r2, size=10, color=C_MUTED)


def add_bullets(slide, left, top, width, height, items, *, size=15):
    box = slide.shapes.add_textbox(left, top, width, height)
    tf = box.text_frame
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(7)
        run = p.add_run()
        run.text = f"• {item}"
        _set_run(run, size=size, color=C_TEXT)
    return box


def add_card(slide, left, top, width, height, title, lines, *, fill=C_WHITE, accent=C_PRIMARY, title_size=14, body_size=12):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    shape.line.color.rgb = C_LINE
    shape.adjustments[0] = 0.08
    strip = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, Inches(0.08), height)
    strip.fill.solid()
    strip.fill.fore_color.rgb = accent
    strip.line.fill.background()
    tb = slide.shapes.add_textbox(left + Inches(0.22), top + Inches(0.12), width - Inches(0.35), Inches(0.36))
    run = tb.text_frame.paragraphs[0].add_run()
    run.text = title
    _set_run(run, size=title_size, bold=True, color=accent)
    body = slide.shapes.add_textbox(left + Inches(0.22), top + Inches(0.48), width - Inches(0.35), height - Inches(0.55))
    tf2 = body.text_frame
    tf2.word_wrap = True
    for i, line in enumerate(lines):
        p = tf2.paragraphs[0] if i == 0 else tf2.add_paragraph()
        p.space_after = Pt(3)
        run = p.add_run()
        run.text = line
        _set_run(run, size=body_size, color=C_TEXT)


def add_kpi(slide, left, top, width, height, value, label, *, accent=C_PRIMARY):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = C_WHITE
    shape.line.color.rgb = C_LINE
    shape.adjustments[0] = 0.12
    topbar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, Inches(0.06))
    topbar.fill.solid()
    topbar.fill.fore_color.rgb = accent
    topbar.line.fill.background()
    tb = slide.shapes.add_textbox(left + Inches(0.1), top + Inches(0.22), width - Inches(0.2), Inches(0.55))
    p = tb.text_frame.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = value
    _set_run(run, size=20, bold=True, color=accent)
    lb = slide.shapes.add_textbox(left + Inches(0.08), top + Inches(0.75), width - Inches(0.16), Inches(0.55))
    tf = lb.text_frame
    tf.word_wrap = True
    p2 = tf.paragraphs[0]
    p2.alignment = PP_ALIGN.CENTER
    r2 = p2.add_run()
    r2.text = label
    _set_run(r2, size=11, color=C_MUTED)


def add_section_tag(slide, left, top, text):
    tag = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, Inches(1.35), Inches(0.32))
    tag.fill.solid()
    tag.fill.fore_color.rgb = C_SOFT
    tag.line.fill.background()
    tag.adjustments[0] = 0.4
    tb = slide.shapes.add_textbox(left, top + Inches(0.02), Inches(1.35), Inches(0.28))
    p = tb.text_frame.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = text
    _set_run(run, size=11, bold=True, color=C_PRIMARY)


def add_picture_safe(slide, path: Path, left, top, width):
    if path.exists():
        slide.shapes.add_picture(str(path), left, top, width=width)
        return True
    return False


def add_shot_with_note(slide, img: str, note_title: str, notes: list[str], *, img_left, note_left, top=Inches(1.2), img_w=Inches(7.2)):
    """左图右文或右图左文：截图 + 说明卡片。"""
    ok = add_picture_safe(slide, ASSETS / img, img_left, top, img_w)
    if not ok:
        ph = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, img_left, top, img_w, Inches(4.6))
        ph.fill.solid()
        ph.fill.fore_color.rgb = C_SOFT
        ph.line.color.rgb = C_LINE
    add_card(slide, note_left, top, Inches(4.7), Inches(5.2), note_title, notes, body_size=13)


def build() -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    slides_meta = []

    def new_slide(title=None, subtitle=None, bg=C_LIGHT):
        s = prs.slides.add_slide(blank)
        add_bg(s, bg)
        if title:
            add_topbar(s, title, subtitle)
        slides_meta.append(s)
        return s

    # ===== 1 封面 =====
    s = new_slide(bg=C_DARK)
    band = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(5.9), Inches(13.333), Inches(1.6))
    band.fill.solid()
    band.fill.fore_color.rgb = RGBColor(0x14, 0x36, 0x5A)
    band.line.fill.background()
    accent = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(5.9), Inches(13.333), Inches(0.08))
    accent.fill.solid()
    accent.fill.fore_color.rgb = C_ACCENT
    accent.line.fill.background()
    t = s.shapes.add_textbox(Inches(0.8), Inches(1.9), Inches(11.7), Inches(2.4))
    tf = t.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = "北京市地面沉降监测系统运行（2026年）"
    _set_run(r, size=28, bold=True, color=C_WHITE)
    p2 = tf.add_paragraph()
    p2.alignment = PP_ALIGN.CENTER
    r2 = p2.add_run()
    r2.text = "基于AI大模型的地面沉降数据智能分析与运维能力提升项目"
    _set_run(r2, size=24, bold=True, color=C_WHITE)
    p3 = tf.add_paragraph()
    p3.alignment = PP_ALIGN.CENTER
    p3.space_before = Pt(16)
    r3 = p3.add_run()
    r3.text = "项目验收汇报"
    _set_run(r3, size=22, bold=True, color=RGBColor(0x7D, 0xD3, 0xC0))
    info = s.shapes.add_textbox(Inches(0.8), Inches(6.2), Inches(11.7), Inches(0.9))
    tf = info.text_frame
    for i, line in enumerate([
        "委托单位：北京市地质环境监测所　　承担单位：北京深启科技有限公司",
        "项目周期：2026年7月7日—2026年12月31日　　汇报时间：2026年12月",
    ]):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = line
        _set_run(run, size=14, color=RGBColor(0xC7, 0xD2, 0xDE))

    # ===== 2 目录 =====
    s = new_slide("汇报目录", "围绕成果验收主线展开")
    agenda = [
        ("01", "项目概况", "背景目标、完成画像与建设规模"),
        ("02", "技术路线与指标", "架构能力、关键技术与指标达成"),
        ("03", "工作内容与成果", "建设工作、系统成果与演示界面"),
        ("04", "管理保障与成效", "进度质量安全与运维成效"),
        ("05", "结论与建议", "验收结论与后续优化方向"),
    ]
    for i, (no, title, desc) in enumerate(agenda):
        x = Inches(0.55 + (i % 3) * 4.2)
        y = Inches(1.35 + (i // 3) * 2.55)
        card = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, Inches(3.9), Inches(2.2))
        card.fill.solid()
        card.fill.fore_color.rgb = C_WHITE
        card.line.color.rgb = C_LINE
        card.adjustments[0] = 0.1
        nb = s.shapes.add_textbox(x + Inches(0.25), y + Inches(0.35), Inches(3.4), Inches(0.5))
        run = nb.text_frame.paragraphs[0].add_run()
        run.text = no
        _set_run(run, size=28, bold=True, color=C_ACCENT)
        tb = s.shapes.add_textbox(x + Inches(0.25), y + Inches(0.95), Inches(3.4), Inches(1.0))
        tf = tb.text_frame
        tf.word_wrap = True
        r1 = tf.paragraphs[0].add_run()
        r1.text = title
        _set_run(r1, size=18, bold=True, color=C_DARK)
        p2 = tf.add_paragraph()
        r2 = p2.add_run()
        r2.text = desc
        _set_run(r2, size=12, color=C_MUTED)

    # ===== 3 项目概况：背景与目标 =====
    s = new_slide("一、项目概况", "建设背景 · 目标任务 · 建设约束")
    add_card(
        s,
        Inches(0.4),
        Inches(1.15),
        Inches(8.2),
        Inches(2.7),
        "建设背景",
        [
            "地面沉降防控已从单一监测转向“监测—分析—研判—服务”一体化，对数据利用与成果编制时效要求更高",
            "既有防控信息管理平台已较好解决“数据能汇、业务能管、结果能看”",
            "仍突出三类痛点：专业知识分散难检索、取数统计环节多耗时长、周报月报等编制负担重",
            "本项目引入本地化大模型与智能分析技术，聚焦“问得快、查得准、报得及时”",
            "在政务云安全可控环境落地，匹配监测数据平台，提升监测网智能化运维与服务保障能力",
        ],
        body_size=13,
    )
    add_card(
        s,
        Inches(8.8),
        Inches(1.15),
        Inches(4.05),
        Inches(2.7),
        "项目定位",
        [
            "门户：北京地面沉降AI智算",
            "周期：2026.7.7—2026.12.31",
            "形态：本地化大模型+知识外挂",
            "能力：问答·查数·报告三类闭环",
            "导向：运维能力智能化提升",
            "部署：政务云安全可控环境",
            "边界：业务库远程只读、不整库镜像",
        ],
        accent=C_ACCENT,
        body_size=12,
    )
    add_section_tag(s, Inches(0.4), Inches(4.0), "五维目标")
    goals = [
        ("智能化", ["智能问答：通用+专业RAG", "智能查数：NL2SQL自助分析", "自动报告：模板化初稿生成", "统一门户一站式可达"]),
        ("安全性", ["门户登录与角色权限", "服务接口身份鉴权", "数据不出域、跨区受控", "只读白名单与审计留痕"]),
        ("可用性", ["≥5人并发稳定运行", "问答/查数/报告可用", "服务可探活、可预热", "故障可处置可恢复"]),
        ("可维护性", ["配置版本化可追溯", "知识增量可回滚", "模板/提示词可迭代", "容器分栈便于运维"]),
        ("可扩展性", ["语义层可持续扩展", "标准接口对外集成", "业务域配置包化", "模板与知识可增补"]),
    ]
    for i, (t, lines) in enumerate(goals):
        add_card(
            s,
            Inches(0.4 + i * 2.55),
            Inches(4.4),
            Inches(2.45),
            Inches(2.15),
            t,
            lines,
            body_size=11,
            title_size=13,
        )

    # ===== 4 完成画像（非单表） =====
    s = new_slide("一、项目概况", "总体完成画像：可演示、可使用、可移交")
    add_bullets(
        s,
        Inches(0.5),
        Inches(1.15),
        Inches(12.3),
        Inches(0.85),
        [
            "已形成本地化大模型底座、知识库与摄入管道、语义层与NL2SQL、报告工作流、统一门户及安全运维闭环",
            "三类核心能力现网可演示可使用；关键指标抽测达标；方案/报告/手册/源码按节点齐套，具备验收条件",
        ],
        size=13,
    )
    status_cards = [
        ("智能问答", C_PRIMARY, [
            "通用问答 + RAG专业问答双通道",
            "多轮会话、会话隔离、超时清理",
            "专业回答附引用，来源可预览",
            "状态：已上线可演示",
        ]),
        ("智能查数", C_ACCENT, [
            "语义层 + Schema Linking收窄",
            "NL2SQL只读执行 + 表图结论",
            "准实时/清洗校准双真源路由",
            "状态：已上线可演示",
        ]),
        ("自动报告", C_PRIMARY, [
            "模板库≥5套（日/周/月/季/年等）",
            "取数→统计→绘图→成文工作流",
            "支持预览复核与Word/PDF导出",
            "状态：已上线可演示",
        ]),
        ("知识工程", C_ACCENT, [
            "异步摄入 + OCR + 混合检索重排",
            "已入库211份，持续向目标扩充",
            "知识可增量、可回滚、可抽检",
            "状态：已建成可运行",
        ]),
        ("模型底座", C_PRIMARY, [
            "本地化LLM + 嵌入 + 重排部署",
            "调优与效果验证≥120小时",
            "模型数据规模≥100万token",
            "状态：已完成",
        ]),
        ("安全运维", C_ACCENT, [
            "门户登录权限 + 接口身份鉴权",
            "跨区只读、SQL网关、审计脱敏",
            "监控巡检与应急预案已落实",
            "状态：已落实",
        ]),
    ]
    for i, (title, accent, lines) in enumerate(status_cards):
        x = Inches(0.4 + (i % 3) * 4.25)
        y = Inches(2.15 + (i // 3) * 2.4)
        add_card(s, x, y, Inches(4.05), Inches(2.25), title, lines, accent=accent, body_size=12)

    # ===== 5 规模与交付 =====
    s = new_slide("一、项目概况", "建设规模与交付形态")
    kpis = [
        ("≥120h", "模型调优验证"),
        ("≥100万", "模型数据token"),
        ("211份", "知识已入库\n（目标≥500/300万字）"),
        ("≥5套", "报告模板"),
        ("≥5人", "并发可用性"),
        ("齐套", "方案/报告/手册/源码"),
    ]
    for i, (v, lab) in enumerate(kpis):
        add_kpi(s, Inches(0.45 + i * 2.15), Inches(1.3), Inches(2.0), Inches(1.55), v, lab, accent=C_PRIMARY if i % 2 == 0 else C_ACCENT)
    add_card(
        s,
        Inches(0.45),
        Inches(3.2),
        Inches(6.1),
        Inches(3.3),
        "任务完成要点（成果视角）",
        [
            "政务云安全可控环境完成本地化模型部署与调优验证",
            "建成知识摄入管道与可检索知识库，支撑专业问答引用",
            "落地语义层、NL2SQL与SQL安全网关，支撑自助查数",
            "建成报告模板引擎与工作流，支持预览复核与导出",
            "统一门户集成问答/查数/报告/知识库/系统管理",
            "落实跨区受控访问、角色权限、接口鉴权与审计监控",
            "形成可演示能力闭环，指标抽测与验收用例可复核",
        ],
        body_size=12,
    )
    add_card(
        s,
        Inches(6.8),
        Inches(3.2),
        Inches(6.0),
        Inches(3.3),
        "交付成果包",
        [
            "实施方案 — 建设依据与过程文件",
            "成果报告 — 验收主文件（纸质5 + 电子1）",
            "用户手册 — 使用培训与操作指引",
            "源代码及安装部署手册 — 运维移交",
            "配套：验收测试记录与指标抽测摘要",
            "",
            "形态：可运行系统 + 可核验能力 + 可移交资料",
            "要求：电子版与纸质版内容一致，便于培训运维",
        ],
        accent=C_ACCENT,
        body_size=12,
    )

    # ===== 6 技术架构（版式） =====
    s = new_slide("二、技术路线与指标", "总体技术路线与部署架构")
    add_card(
        s,
        Inches(0.4),
        Inches(1.15),
        Inches(5.9),
        Inches(2.55),
        "组合引擎主线",
        [
            "通用大模型中枢 + RAG知识外挂",
            "+ 受控NL2SQL + 模板化报告工作流",
            "交互 / 服务 / 数据知识 / 基础模型 四层协同",
            "知识资产本地治理，业务数据远程只读引用",
            "安全内建：登录权限、接口鉴权、SQL网关、审计",
            "工程原则：数据最小化、模型可控、配置可回滚",
        ],
        body_size=13,
    )
    layers = [
        ("交互层", ["智能问答入口", "数据查询入口", "报告/知识库/管理", "表图文一体呈现"]),
        ("服务层", ["统一接口鉴权", "RAG编排引擎", "NL2SQL+安全网关", "报告引擎与任务队列"]),
        ("数据层", ["语义元数据约束", "向量+关键词索引", "报告模板与成果", "会话热数据与审计"]),
        ("模型层", ["国产OS+容器分栈", "NPU推理资源池", "vLLM大语言模型", "嵌入/重排模型服务"]),
    ]
    for i, (t, lines) in enumerate(layers):
        add_card(s, Inches(0.4 + i * 1.5), Inches(3.9), Inches(1.4), Inches(2.55), t, lines, body_size=10, title_size=12)
    # right side image or security card
    arch = ASSETS / "架构图_AI地面沉降智能分析与运维系统.png"
    if not arch.exists():
        arch = ASSETS / "plan_img_04.png"
    if not add_picture_safe(s, arch, Inches(6.5), Inches(1.2), Inches(6.3)):
        add_card(
            s,
            Inches(6.5),
            Inches(1.2),
            Inches(6.3),
            Inches(5.3),
            "安全与部署边界",
            [
                "政务外网区本地化部署，无公网映射",
                "六里桥业务库远程只读，不整库镜像",
                "门户登录权限 + 服务接口身份鉴权",
                "IP/端口白名单 + SQL安全网关",
                "表范围/JOIN白名单与危险语句拦截",
                "会话隔离、审计留痕、敏感字段脱敏",
                "容器分栈组网，缩小横向暴露面",
            ],
            body_size=13,
        )
    else:
        note = s.shapes.add_textbox(Inches(6.5), Inches(6.35), Inches(6.3), Inches(0.4))
        p = note.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = "系统架构示意（成果报告配套图）"
        _set_run(run, size=11, color=C_MUTED)

    # ===== 7 关键技术 =====
    s = new_slide("二、技术路线与指标", "三大关键技术能力")
    add_card(s, Inches(0.35), Inches(1.2), Inches(4.15), Inches(5.5), "RAG知识外挂", [
        "多格式解析 + 扫描件OCR",
        "异步摄入队列、失败重试",
        "向量 + 关键词混合检索",
        "重排序提升相关度",
        "回答强制引用溯源展示",
        "知识版本可回滚、可抽检",
        "",
        "成果体现",
        "· 专业问答依据可核查",
        "· 知识可持续扩库运营",
        "· 已入库211份并持续扩充",
        "· 降低无依据扩写风险",
    ], body_size=13)
    add_card(s, Inches(4.6), Inches(1.2), Inches(4.15), Inches(5.5), "NL2SQL智能查数", [
        "语义层统一站点/指标/时间口径",
        "Schema Linking收窄表列与JOIN",
        "自然语言生成只读SQL",
        "表范围/JOIN白名单双重约束",
        "准实时与清洗校准双真源路由",
        "超时行数限制 + 操作审计",
        "",
        "成果体现",
        "· 一线可自助取数出图",
        "· 问数过程可审计可复核",
        "· 危险/越权语句可拦截",
        "· SQL正确率抽测达标",
    ], accent=C_ACCENT, body_size=13)
    add_card(s, Inches(8.85), Inches(1.2), Inches(4.05), Inches(5.5), "报告工作流", [
        "模板引擎：日/周/月/季/年等",
        "不少于5套标准模板可选用",
        "AnalysisAgent编排取数成文",
        "数值槽位绑定查询结果",
        "运维附表走受控SQL模板",
        "支持预览、复核与导出",
        "",
        "成果体现",
        "· 例行报告初稿快速生成",
        "· 单站≤30秒 / 全网≤5分钟",
        "· 覆盖率与填充准确率达标",
        "· 正式稿须人工确认",
    ], body_size=13)

    # ===== 8 技术示意 =====
    s = new_slide("二、技术路线与指标", "知识工程与问数/报告技术示意")
    add_picture_safe(s, ASSETS / "tech_51_kb_llm.png", Inches(0.35), Inches(1.2), Inches(6.3))
    add_picture_safe(s, ASSETS / "tech_52_nl2sql_report.png", Inches(6.75), Inches(1.2), Inches(6.2))
    cap = s.shapes.add_textbox(Inches(0.4), Inches(6.5), Inches(12.5), Inches(0.35))
    p = cap.text_frame.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    run = p.add_run()
    run.text = "左：知识库与大模型成果构成　　右：NL2SQL问数与报告工作流闭环"
    _set_run(run, size=12, color=C_MUTED)

    # ===== 9 指标 KPI 版 =====
    s = new_slide("二、技术路线与指标", "关键指标达成（版本冻结后抽测）")
    metrics = [
        ("≥5人", "并发访问", C_OK),
        ("≥85%", "检索召回率", C_PRIMARY),
        ("≥88%", "问答准确率", C_PRIMARY),
        ("≤10%", "幻觉率", C_ACCENT),
        ("≥85%", "SQL正确率", C_OK),
        ("≤1秒", "向量检索", C_PRIMARY),
        ("3-10秒", "通用问答", C_ACCENT),
        ("5-12秒", "知识库问答", C_ACCENT),
        ("≤30秒", "单站报告", C_OK),
        ("≤5分钟", "全网报告", C_OK),
        ("≥90%", "报告覆盖/填充", C_PRIMARY),
        ("≥120h", "模型调优", C_ACCENT),
    ]
    for i, (v, lab, c) in enumerate(metrics):
        x = Inches(0.4 + (i % 6) * 2.15)
        y = Inches(1.25 + (i // 6) * 2.35)
        add_kpi(s, x, y, Inches(2.0), Inches(2.1), v, lab + "\n已达成", accent=c)
    tip = s.shapes.add_textbox(Inches(0.5), Inches(6.1), Inches(12.2), Inches(0.7))
    tf = tip.text_frame
    tf.word_wrap = True
    run = tf.paragraphs[0].add_run()
    run.text = "验证说明：质量/性能/规模/并发分轨抽测；标准问集人工评判 + 端到端计时 + 安全负向用例；版本冻结后留存评测表与日志摘要，证据可复核。上述KPI均为“已达成”。"
    _set_run(run, size=12, color=C_MUTED)

    # ===== 10 工作内容 =====
    s = new_slide("三、工作内容与成果", "主要建设工作（支撑成果形成）")
    items = [
        ("底座建设", C_PRIMARY, [
            "大模型本地化部署与调优",
            "嵌入/重排服务协同部署",
            "知识库基座与异步摄入管道",
            "扫描件OCR与失败重试",
            "知识维护（已入库211份）",
            "配置版本化、服务可回滚",
            "",
            "支撑：问答/查数/报告底座",
        ]),
        ("智能能力", C_ACCENT, [
            "语义建模统一业务口径",
            "Schema Linking表列收窄",
            "NL2SQL + 表/JOIN白名单",
            "双真源路由防口径混用",
            "问答双通道（通用+专业）",
            "报告模板与工作流智能体",
            "",
            "支撑：三类核心业务能力",
        ]),
        ("门户集成", C_PRIMARY, [
            "北京地面沉降AI智算统一入口",
            "左导航+页签+工作区布局",
            "问答/查数/报告同屏可达",
            "表图文一体化结果呈现",
            "知识分类目录与摄入状态",
            "菜单/用户/角色管理入口",
            "",
            "支撑：业务演示与日常使用",
        ]),
        ("运维安全", C_ACCENT, [
            "监控巡检与应急预案",
            "门户登录与角色授权",
            "服务接口身份鉴权",
            "跨区白名单最小开放",
            "只读账号与SQL安全网关",
            "审计留痕与敏感字段脱敏",
            "",
            "支撑：稳定可控可移交运行",
        ]),
    ]
    for i, (title, accent, lines) in enumerate(items):
        add_card(s, Inches(0.35 + i * 3.25), Inches(1.25), Inches(3.1), Inches(5.4), title, lines, accent=accent, body_size=13)

    # ===== 11 成果总览突出 =====
    s = new_slide("三、工作内容与成果", "核心成果总览（验收关注点）")
    add_card(s, Inches(0.4), Inches(1.2), Inches(4.15), Inches(5.5), "成果一：可运行系统", [
        "本地化模型推理服务可运行、可回滚",
        "知识库可检索、可引用、可增量维护",
        "三类智能能力统一门户可达",
        "跨区只读取数链路已打通",
        "问答/查数/报告形成业务闭环",
        "",
        "验收看点",
        "· 登录后五大功能菜单齐全",
        "· 三类能力可完整演示走通",
        "· 结果区表图文呈现清晰",
    ], body_size=13)
    add_card(s, Inches(4.65), Inches(1.2), Inches(4.15), Inches(5.5), "成果二：可核验能力", [
        "关键性能与质量指标抽测达标",
        "专业问答含相关引用并可预览",
        "问数经白名单校验与审计可控",
        "报告可预览、复核并导出",
        "安全负向用例可拦截可追溯",
        "",
        "验收看点",
        "· 对照指标KPI与演示问法",
        "· 重点抽测登录/问答/查数",
        "· 重点抽测报告与安全拦截",
    ], accent=C_ACCENT, body_size=13)
    add_card(s, Inches(8.9), Inches(1.2), Inches(4.0), Inches(5.5), "成果三：可移交资料", [
        "实施方案（建设依据）",
        "成果报告（验收主文件）",
        "用户手册（培训操作）",
        "源码及安装部署手册",
        "纸质5份 + 电子1份齐套",
        "",
        "验收看点",
        "· 资料名称与份数齐全",
        "· 电子版与纸质版一致",
        "· 可支撑培训与运维移交",
    ], body_size=13)

    # ===== 12-15 截图 + 文字说明 =====
    shot_pages = [
        (
            "成果演示 · 登录与智能问答",
            "02_home.png",
            "智能问答成果说明",
            [
                "操作路径",
                "登录门户 → 智能问答首页 → 提问/追问",
                "可新建会话，避免主题串扰",
                "",
                "能力与成果",
                "通用问答 + 专业RAG问答双通道",
                "多轮上下文保持，会话可隔离",
                "专业回答展示知识来源并可预览",
                "缩短规范检索与咨询沟通成本",
                "",
                "验收看点",
                "回答可用；引用相关；登录准入有效",
            ],
        ),
        (
            "成果演示 · 数据查询",
            "05_query.png",
            "智能查数成果说明",
            [
                "操作路径",
                "进入数据查询（左树导航+自然语言检索）",
                "输入行政区/站点/时段等条件 → 查询",
                "",
                "能力与成果",
                "立体监测网络类目导航（类型-区-站）",
                "NL2SQL + 语义层 + Schema Linking",
                "输出明细表、结论、来源与逻辑摘要",
                "双真源分流，降低口径混用风险",
                "",
                "验收看点",
                "结果与条件一致；危险语句不可写库",
            ],
        ),
        (
            "成果演示 · 报告生成",
            "06_report.png",
            "自动化报告成果说明",
            [
                "操作路径",
                "按日/周/月/季/年筛选或生成智能报告",
                "设站点/时段 → 生成 → 预览/下载",
                "",
                "能力与成果",
                "日/周/月/季/年等模板不少于5套",
                "取数统计→绘图→成文→人工复核",
                "数值槽位绑定查询，降低臆造风险",
                "显著压缩例行报告初稿准备周期",
                "",
                "验收看点",
                "时延达标；导出可打开；正式稿需复核",
            ],
        ),
        (
            "成果演示 · 知识库与系统管理",
            "07_kb.png",
            "知识与运维管理成果",
            [
                "操作路径",
                "知识库：分类目录/状态筛选 → 预览/添加",
                "系统管理：菜单/用户/角色管理",
                "",
                "能力与成果",
                "支持扫描件OCR与异步摄入管道",
                "知识可增量更新、短时可见可检索",
                "门户权限与接口鉴权联动管控",
                "支撑可持续运营与安全运维",
                "",
                "验收看点",
                "文档可检索预览；管理功能按权可见",
            ],
        ),
    ]
    for title, img, note_title, notes in shot_pages:
        s = new_slide("三、工作内容与成果", title)
        add_shot_with_note(
            s,
            img,
            note_title,
            notes,
            img_left=Inches(0.35),
            note_left=Inches(7.9),
            top=Inches(1.2),
            img_w=Inches(7.3),
        )

    # ===== 16 管理保障 =====
    s = new_slide("四、管理保障与成效", "进度 · 质量 · 安全保密")
    add_card(s, Inches(0.35), Inches(1.2), Inches(4.15), Inches(5.5), "进度保障", [
        "里程碑：环境→通路→能力→测试→验收",
        "周例会跟踪节点与风险项",
        "外部依赖（网络策略/数据通路）专项盯办",
        "出现偏差时优先保障关键演示路径",
        "验收前统一版本冻结与交付齐套盘点",
        "",
        "关键节点",
        "· 方案：合同签订后15个工作日",
        "· 报告/手册/源码：按约定节点提交",
        "· 试运行问题按日清周结闭环",
    ], body_size=13)
    add_card(s, Inches(4.6), Inches(1.2), Inches(4.15), Inches(5.5), "质量保障", [
        "门禁：自测→集成→性能安全→试用→验收",
        "建设指标映射为可执行验收用例",
        "模型/提示词/模板/白名单版本化可回滚",
        "报告关键数值与查数结果交叉核对",
        "质量问题建立清单与回归验证",
        "",
        "控制要求",
        "· 严重缺陷未关闭不得进入验收",
        "· 报告质量问题按约定免费更正",
        "· 抽测证据留存便于现场复核",
    ], accent=C_ACCENT, body_size=13)
    add_card(s, Inches(8.85), Inches(1.2), Inches(4.05), Inches(5.5), "安全保密", [
        "门户登录权限 + 服务接口身份鉴权",
        "本地化部署，严禁公网映射暴露",
        "跨区按IP/端口白名单最小开放",
        "业务库只读账号 + SQL安全网关",
        "表/JOIN白名单与危险语句拦截",
        "会话隔离、审计留痕、敏感脱敏",
        "传输与存储按约定加密保护",
        "漏洞整改：高危24h / 中危72h",
        "人员保密协议与专机专用要求",
    ], body_size=12)

    # ===== 17 成效 =====
    s = new_slide("四、管理保障与成效", "运维能力提升成效")
    add_bullets(
        s,
        Inches(0.5),
        Inches(1.15),
        Inches(12.3),
        Inches(0.7),
        ["成效导向：由“被动响应、经验驱动”转向“智能辅助、流程闭环、证据可追”，提升监测网整体运维效能"],
        size=14,
    )
    effects = [
        ("规范咨询", ["传统：翻阅资料、找人问耗时长", "成效：自然语言快速定位条款", "并展示引用依据，便于核对", "价值：降低培训与沟通成本"]),
        ("日常取数", ["传统：依赖专职编写SQL取数", "成效：自然语言自助查数出图", "口径经语义层与双真源约束", "价值：缩短研判响应时间"]),
        ("例行报告", ["传统：手工填表制图负担重", "成效：模板一键生成报告初稿", "数值绑定查询，可复核导出", "价值：压缩周报月报准备周期"]),
        ("异常排查", ["传统：多系统切换、难追溯", "成效：统一门户集中操作入口", "请求与分析过程可审计留痕", "价值：问题定位更快更清晰"]),
        ("系统保障", ["传统：被动报修、恢复偏慢", "成效：监控告警与应急预案", "容器化部署降低环境漂移", "价值：提升服务连续性"]),
        ("知识更新", ["传统：资料难以及时进入服务", "成效：增量入库短时可见可检索", "支持扫描件OCR与版本回滚", "价值：知识服务可持续运营"]),
    ]
    for i, (scene, lines) in enumerate(effects):
        x = Inches(0.4 + (i % 3) * 4.25)
        y = Inches(2.0 + (i // 3) * 2.45)
        add_card(
            s,
            x,
            y,
            Inches(4.05),
            Inches(2.3),
            scene,
            lines,
            accent=C_PRIMARY if i % 2 == 0 else C_ACCENT,
            body_size=12,
        )

    # ===== 18 结论 =====
    s = new_slide("五、结论与建议", "项目结论")
    conclusions = [
        ("建设完成", "完成本地化大模型、知识库与摄入管道、语义层与NL2SQL、报告工作流、统一门户及安全运维等建设内容，形成可运行交付形态"),
        ("能力形成", "智能问答、智能数据查询与分析、自动化报告生成三类能力现网可演示、可使用，覆盖咨询、取数、出报告闭环"),
        ("指标达标", "并发、召回、准确、时延、SQL正确率、报告效能等关键指标抽测达标；登录权限、接口鉴权与跨区受控访问已落实"),
        ("问题破解", "以组合引擎、引用溯源、只读网关与人工复核，有效缓解专业知识检索难、取数分析慢、报告编制负担重等问题"),
        ("验收条件", "为地面沉降监测防控与运维保障提供智能化支撑，推动运维向智能辅助转变，监测网运维效能提升，具备验收条件"),
    ]
    for i, (t, d) in enumerate(conclusions):
        y = Inches(1.2 + i * 1.05)
        tag = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.45), y, Inches(1.7), Inches(0.85))
        tag.fill.solid()
        tag.fill.fore_color.rgb = C_DARK if i < 4 else C_ACCENT
        tag.line.fill.background()
        tag.adjustments[0] = 0.15
        tb = s.shapes.add_textbox(Inches(0.45), y + Inches(0.22), Inches(1.7), Inches(0.5))
        p = tb.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = t
        _set_run(run, size=13, bold=True, color=C_WHITE)
        body = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(2.3), y, Inches(10.5), Inches(0.85))
        body.fill.solid()
        body.fill.fore_color.rgb = C_WHITE
        body.line.color.rgb = C_LINE
        body.adjustments[0] = 0.1
        bx = s.shapes.add_textbox(Inches(2.5), y + Inches(0.18), Inches(10.1), Inches(0.55))
        tf = bx.text_frame
        tf.word_wrap = True
        run = tf.paragraphs[0].add_run()
        run.text = d
        _set_run(run, size=14, color=C_TEXT)

    # ===== 19 建议 =====
    s = new_slide("五、结论与建议", "优化建议")
    suggestions = [
        ("知识扩充", [
            "持续扩充知识库规模与质量",
            "完善扫描件OCR抽检机制",
            "建立失效资料及时下架流程",
            "巩固专业问答召回与准确",
        ]),
        ("问数迭代", [
            "持续积累NL2SQL问答对与难例",
            "迭代语义层与Schema Linking",
            "同步更新表/JOIN白名单",
            "提升复杂问法下SQL准确率",
        ]),
        ("报告优化", [
            "结合高频场景优化模板结构",
            "完善槽位规则与口径绑定",
            "增强自动文本专业表述",
            "丰富图表类型与专题表达",
        ]),
        ("算力提升", [
            "适时提升GPU等算力与推理容量",
            "支撑NL2SQL复杂问数解析",
            "增强多轮问答逻辑分析能力",
            "支撑报告中沉降趋势研判与预测",
        ]),
        ("安全运维", [
            "常态核查跨区只读连通与账号权限",
            "库表变更后同步表/JOIN白名单",
            "按需轮换Service API Key并复核门户角色",
            "加强鉴权失败、危险SQL拦截等审计抽查",
        ]),
        ("易用推广", [
            "按角色开展问答/查数/报告操作培训",
            "在门户沉淀高频沉降问法快捷入口",
            "梳理单站/分区等报告常用生成路径",
            "结合用户手册持续收集一线使用反馈",
        ]),
    ]
    for i, (t, lines) in enumerate(suggestions):
        x = Inches(0.4 + (i % 3) * 4.25)
        y = Inches(1.25 + (i // 3) * 2.75)
        add_card(s, x, y, Inches(4.05), Inches(2.55), t, lines, accent=C_ACCENT if i % 2 else C_PRIMARY, body_size=13)

    # ===== 20 请审议 =====
    s = new_slide(bg=C_DARK)
    band = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(3.0), Inches(13.333), Inches(1.6))
    band.fill.solid()
    band.fill.fore_color.rgb = RGBColor(0x14, 0x36, 0x5A)
    band.line.fill.background()
    t = s.shapes.add_textbox(Inches(0.8), Inches(2.5), Inches(11.7), Inches(2.2))
    tf = t.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = "汇报完毕，请各位领导、专家审议验收"
    _set_run(r, size=28, bold=True, color=C_WHITE)
    p2 = tf.add_paragraph()
    p2.alignment = PP_ALIGN.CENTER
    p2.space_before = Pt(14)
    r2 = p2.add_run()
    r2.text = "谢谢！"
    _set_run(r2, size=24, bold=True, color=RGBColor(0x7D, 0xD3, 0xC0))

    total = len(prs.slides)
    for i, slide in enumerate(prs.slides):
        if i == 0 or i == total - 1:
            continue
        add_footer(slide, i + 1, total)

    prs.save(str(OUT))
    return OUT


if __name__ == "__main__":
    print("wrote", build())
