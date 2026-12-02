# -*- coding: utf-8 -*-
from pathlib import Path
from docx import Document

path = Path(r"f:\workspace\developer\models_app\models_app_framework\docs\地降所需求及数据相关\合同\2 大模型合同--运行项目---29.6万元.docx")
doc = Document(str(path))
out = Path(__file__).resolve().parent / "_contract_extract.txt"
lines = []
lines.append(f"paragraphs={len(doc.paragraphs)} tables={len(doc.tables)}\n")
lines.append("=== PARAS ===")
for i, p in enumerate(doc.paragraphs):
    t = (p.text or "").rstrip()
    if t.strip():
        lines.append(f"{i:04d}|{t}")
lines.append("\n=== TABLES ===")
for ti, tb in enumerate(doc.tables):
    lines.append(f"\n--- table {ti} ---")
    for row in tb.rows:
        cells = [c.text.replace("\n", " / ").strip() for c in row.cells]
        lines.append(" | ".join(cells))
out.write_text("\n".join(lines), encoding="utf-8")
print("wrote", out, "size", out.stat().st_size)
