# -*- coding: utf-8 -*-
"""验收资料 Word 公共样式：对齐实施方案（Letter页边距、黑体标题、宋体正文、1.5倍行距）。"""
from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

PAGE_W, PAGE_H = Inches(8.5), Inches(11.0)
ML, MR, MT, MB = Inches(0.88), Inches(0.82), Inches(0.78), Inches(0.70)

ASSETS = Path(__file__).resolve().parent / "_assets"

META = {
    "project": "北京市地面沉降监测系统运行（2026年）—基于AI大模型的地面沉降数据智能分析与运维能力提升",
    "party_a": "北京市地质环境监测所",
    "party_b": "北京深启科技有限公司",
    "portal": "北京地面沉降AI智算",
    "url": "http://192.171.179.65:3300/",
    "period": "自合同签订之日起至2026年12月31日",
}


def set_run_font(run, *, east: str, ascii_font: str = "Times New Roman", size_pt: float, bold: bool | None = None):
    run.font.name = ascii_font
    run.font.size = Pt(size_pt)
    if bold is not None:
        run.bold = bold
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn("w:ascii"), ascii_font)
    rFonts.set(qn("w:hAnsi"), ascii_font)
    rFonts.set(qn("w:eastAsia"), east)
    rFonts.set(qn("w:cs"), ascii_font)


def clean_cn(text: str) -> str:
    t = text.replace("\u3000", "").strip()
    t = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", t)
    t = re.sub(r"\s+([，。；：、！？）》」』】])", r"\1", t)
    t = re.sub(r"([（《「『【])\s+", r"\1", t)
    return t


class DocBuilder:
    def __init__(self) -> None:
        self.doc = Document()
        self.fig_no = 0
        self.tbl_no = 0
        self._setup_page()
        self._setup_styles()

    def _setup_page(self) -> None:
        for sec in self.doc.sections:
            sec.page_width = PAGE_W
            sec.page_height = PAGE_H
            sec.left_margin = ML
            sec.right_margin = MR
            sec.top_margin = MT
            sec.bottom_margin = MB

    def _setup_styles(self) -> None:
        normal = self.doc.styles["Normal"]
        normal.font.name = "Times New Roman"
        normal.font.size = Pt(12)
        normal._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
        pf = normal.paragraph_format
        pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
        pf.space_after = Pt(0)
        pf.space_before = Pt(0)
        pf.first_line_indent = Pt(24)
        for name, size in [("Heading 1", 16), ("Heading 2", 15), ("Heading 3", 14)]:
            st = self.doc.styles[name]
            st.font.name = "黑体"
            st.font.size = Pt(size)
            st.font.bold = True
            st.font.color.rgb = RGBColor(0, 0, 0)
            st._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
            st.paragraph_format.first_line_indent = Pt(0)
            st.paragraph_format.space_before = Pt(12)
            st.paragraph_format.space_after = Pt(6)
            st.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE

    def h1(self, text: str) -> None:
        p = self.doc.add_heading(clean_cn(text), level=1)
        for run in p.runs:
            set_run_font(run, east="黑体", ascii_font="黑体", size_pt=16, bold=True)

    def h2(self, text: str) -> None:
        p = self.doc.add_heading(clean_cn(text), level=2)
        for run in p.runs:
            set_run_font(run, east="黑体", ascii_font="黑体", size_pt=15, bold=True)

    def h3(self, text: str) -> None:
        p = self.doc.add_heading(clean_cn(text), level=3)
        for run in p.runs:
            set_run_font(run, east="黑体", ascii_font="黑体", size_pt=14, bold=True)

    def body(self, text: str) -> None:
        p = self.doc.add_paragraph()
        set_run_font(p.add_run(clean_cn(text)), east="宋体", size_pt=12)
        p.paragraph_format.first_line_indent = Pt(24)
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE

    def bullet(self, text: str) -> None:
        p = self.doc.add_paragraph(style="List Bullet")
        p.clear()
        set_run_font(p.add_run(clean_cn(text)), east="宋体", size_pt=12)
        p.paragraph_format.first_line_indent = Pt(0)
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE

    def numbered(self, text: str) -> None:
        p = self.doc.add_paragraph(style="List Number")
        p.clear()
        set_run_font(p.add_run(clean_cn(text)), east="宋体", size_pt=12)
        p.paragraph_format.first_line_indent = Pt(0)
        p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE

    def caption(self, text: str) -> None:
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Pt(0)
        set_run_font(p.add_run(clean_cn(text)), east="宋体", size_pt=12)

    def center_line(self, text: str, *, size: float = 22, east: str = "黑体") -> None:
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Pt(0)
        set_run_font(p.add_run(clean_cn(text)), east=east, ascii_font=east, size_pt=size, bold=True)

    def blank(self, n: int = 1) -> None:
        for _ in range(n):
            self.doc.add_paragraph("")

    def table(self, headers: list[str], rows: list[list[str]], title: str | None = None) -> None:
        if title:
            self.tbl_no += 1
            self.caption(f"表{self.tbl_no} {title}")
        tb = self.doc.add_table(rows=1 + len(rows), cols=len(headers))
        tb.style = "Table Grid"
        for j, h in enumerate(headers):
            cell = tb.rows[0].cells[j]
            cell.text = clean_cn(h)
            for para in cell.paragraphs:
                para.paragraph_format.first_line_indent = Pt(0)
                for run in para.runs:
                    set_run_font(run, east="黑体", size_pt=10.5, bold=True)
        for i, row in enumerate(rows):
            for j, val in enumerate(row):
                cell = tb.rows[i + 1].cells[j]
                cell.text = clean_cn(str(val))
                for para in cell.paragraphs:
                    para.paragraph_format.first_line_indent = Pt(0)
                    for run in para.runs:
                        set_run_font(run, east="宋体", size_pt=10.5)
        self.doc.add_paragraph("")

    def fig(self, name: str, title: str, width: float = 6.0, assets: Path | None = None) -> None:
        self.fig_no += 1
        root = assets or ASSETS
        path = root / name
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Pt(0)
        if path.exists():
            p.add_run().add_picture(str(path), width=Inches(width))
        else:
            set_run_font(p.add_run(clean_cn(f"【插图占位：{title}】")), east="宋体", size_pt=12)
        self.caption(f"图{self.fig_no} {title}")

    def code_block(self, text: str) -> None:
        """等宽风格段落（宋体小字），用于命令/配置摘录。"""
        for line in text.strip("\n").splitlines():
            p = self.doc.add_paragraph()
            p.paragraph_format.first_line_indent = Pt(0)
            p.paragraph_format.line_spacing_rule = WD_LINE_SPACING.SINGLE
            p.paragraph_format.space_after = Pt(0)
            set_run_font(p.add_run(line if line else " "), east="宋体", ascii_font="Consolas", size_pt=9)

    def pb(self) -> None:
        self.doc.add_page_break()

    def toc(self, items: list[str]) -> None:
        self.h1("目录")
        for item in items:
            p = self.doc.add_paragraph()
            p.paragraph_format.first_line_indent = Pt(0)
            set_run_font(p.add_run(clean_cn(item)), east="宋体", size_pt=12)
        self.pb()

    def save(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(path))
        return path
