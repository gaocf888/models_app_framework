# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

path = Path(__file__).resolve().parents[1] / "实施方案" / (
    "北京市地面沉降监测系统运行（2026年）—基于AI大模型的地面沉降数据智能分析与运维能力提升项目实施方案 - 修改稿 - 20260901.docx"
)
doc = Document(str(path))
out = Path(__file__).resolve().parent / "_plan_extract.txt"


def east_asia(run) -> str | None:
    try:
        rPr = run._element.rPr
        if rPr is None or rPr.rFonts is None:
            return None
        return rPr.rFonts.get(qn("w:eastAsia"))
    except Exception:
        return None


lines: list[str] = []
lines.append("=== OUTLINE ===")
for p in doc.paragraphs:
    t = (p.text or "").strip()
    if not t:
        continue
    st = p.style.name if p.style else ""
    keep = False
    if st.startswith("Heading") or "标题" in st:
        keep = True
    if t.startswith(("一、", "二、", "三、", "四、", "五、", "六、", "七、", "八、", "九、", "十、")):
        keep = True
    if t.startswith(("（一）", "（二）", "（三）", "（四）", "（五）", "（六）", "（七）", "（八）", "（九）", "（十）")):
        keep = True
    if keep:
        lines.append(f"[{st}] {t[:120]}")

lines.append("\n=== FIRST 120 NON-EMPTY PARAS (style/font) ===")
n = 0
for p in doc.paragraphs:
    t = (p.text or "").strip()
    if not t:
        continue
    st = p.style.name if p.style else ""
    ri = []
    for r in p.runs[:2]:
        f = r.font
        ri.append(
            f"font={f.name}/ea={east_asia(r)}/sz={f.size.pt if f.size else None}/bold={f.bold}/txt={r.text[:30]!r}"
        )
    lines.append(f"{n:03d} [{st}] {t[:100]} | {'; '.join(ri)}")
    n += 1
    if n >= 120:
        break

lines.append("\n=== SECTIONS ===")
for i, sec in enumerate(doc.sections):
    lines.append(
        f"Section {i}: {sec.page_width.inches:.2f}x{sec.page_height.inches:.2f}in "
        f"L{sec.left_margin.inches:.2f} R{sec.right_margin.inches:.2f} "
        f"T{sec.top_margin.inches:.2f} B{sec.bottom_margin.inches:.2f}"
    )

lines.append(f"\nparagraphs={len(doc.paragraphs)} tables={len(doc.tables)}")

# dump full text for content planning (truncated)
lines.append("\n=== FULL TEXT (truncated 80k) ===")
full = "\n".join(p.text for p in doc.paragraphs if (p.text or "").strip())
lines.append(full[:80000])

out.write_text("\n".join(lines), encoding="utf-8")
print("wrote", out, "chars", out.stat().st_size)
