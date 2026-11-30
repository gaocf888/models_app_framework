"""地面沉降对外表述：表图保留有符号数，正文用绝对值 + 沉降/回弹。

计算仍是 Δ = 窗末 − 窗初。与季报表图一致：负值=沉降，正值=回弹。
对外正文禁止出现 Δ、公式和内部字段名。
"""

from __future__ import annotations

import re
from typing import Any

# 希腊大写 Δ(U+0394)、增分号 ∆(U+2206)、小写 δ，以及 LaTeX/ASCII 写法
_DELTA_CHAR = r"(?:[Δ∆δ]|\\Delta|\\delta)"
_CMP = r"[<＜>≤＞≥]=?"

_FORMULA_PATTERNS = (
    # 「，Δ < 0」「$\Delta>0$」整段删掉，避免残留「 < 0」或孤立 $
    re.compile(
        rf"[，,、；;]?\s*\$?\s*{_DELTA_CHAR}\s*\$?\s*{_CMP}\s*0\.?\s*\$?"
    ),
    re.compile(rf"\$?\s*{_DELTA_CHAR}\s*\$?\s*=\s*[^\n。；;$]*\$?"),
    re.compile(r"\$\s*\\?Delta\s*" + _CMP + r"\s*0\s*\$", re.IGNORECASE),
    re.compile(r"total_settle(?:\s*\([^)]*\))?"),
    re.compile(r"\bdelta_mm\b"),
    re.compile(r"窗初\s*[−\-－]\s*窗末"),
    re.compile(r"窗末\s*[−\-－]\s*窗初"),
    re.compile(rf"\$?\s*{_DELTA_CHAR}\s*\$?"),
    re.compile(r"[Δ∆δ]"),
)


def is_sink(delta: float) -> bool:
    """有符号周期变化 <0 为沉降。"""
    return float(delta) < 0


def is_rebound(delta: float) -> bool:
    """有符号周期变化 >0 为回弹。"""
    return float(delta) > 0


def movement_word(delta: float) -> str:
    if is_sink(delta):
        return "沉降"
    if is_rebound(delta):
        return "回弹"
    return "持平"


def format_mm(val: float, *, signed: bool = False) -> str:
    """正文默认绝对值 + 毫米；表图用 signed=True 保留符号。"""
    n = float(val)
    if signed:
        return f"{n:.2f}"
    return f"{abs(n):.2f}毫米"


def format_mm_signed(val: float) -> str:
    return f"{float(val):.2f}"


def round_mm(val: Any) -> float | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return None


def strip_formula_text(text: str) -> str:
    out = text or ""
    for pat in _FORMULA_PATTERNS:
        out = pat.sub("", out)
    # 删符号后可能留下的空洞标点
    out = re.sub(r"[，,、]{2,}", "，", out)
    out = re.sub(r"，\s*。", "。", out)
    out = re.sub(r"。{2,}", "。", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()
