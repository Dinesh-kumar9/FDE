"""The Knowledge Base: loaded once, sent whole to the model."""
import re
from functools import lru_cache

from .config import ROOT

KB_PATH = ROOT / "kb" / "knowledge_base.md"


@lru_cache
def text() -> str:
    return KB_PATH.read_text(encoding="utf-8")


@lru_cache
def sections() -> dict[str, str]:
    """Numbered sections, e.g. {"3.1": "AI FDE Accelerator"}."""
    found = re.findall(r"^(?:# (\d)|## (\d\.\d)) (.+)$", text(), flags=re.M)
    return {top or sub: title.strip() for top, sub, title in found}
