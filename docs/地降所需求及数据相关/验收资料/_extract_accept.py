# -*- coding: utf-8 -*-
from pathlib import Path
from docx import Document

path = Path(__file__).resolve().parents[1] / "实施方案" / (
    "北京市地面沉降监测系统运行（2026年）—基于AI大模型的地面沉降数据智能分析与运维能力提升项目实施方案 - 修改稿 - 20260901.docx"
)
doc = Document(str(path))
out = Path(__file__).resolve().parent / "_accept_tables.txt"
lines = []

# find acceptance related paragraphs
keys = ("验收", "指标", "不少于", "交付", "测试项", "试运行", "并发", "模板", "知识库")
buf = []
for p in doc.paragraphs:
    t = (p.text or "").strip()
    if not t:
        continue
    if any(k in t for k in keys) or (p.style and p.style.name.startswith("Heading")):
        buf.append(f"[{p.style.name if p.style else ''}] {t}")

lines.append("=== KEY PARAS ===")
lines.extend(buf)

lines.append("\n=== TABLES ===")
for i, tb in enumerate(doc.tables):
    lines.append(f"\n--- table {i} rows={len(tb.rows)} cols={len(tb.columns)} ---")
    for r_i, row in enumerate(tb.rows[:25]):
        cells = [c.text.replace("\n", " ").strip() for c in row.cells]
        lines.append(" | ".join(cells))

out.write_text("\n".join(lines), encoding="utf-8")
print("wrote", out, "paras", len(buf), "tables", len(doc.tables))
