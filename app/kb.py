"""The Knowledge Base document and its numbered sections."""
import re
from functools import lru_cache
from urllib.parse import quote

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


def passage(number: str) -> str:
    """One section as written, up to the next numbered heading."""
    start = re.search(rf"^#+ {re.escape(number)} .+$", text(), flags=re.M)
    if not start:
        return ""
    end = re.search(r"^(?:# \d|## \d\.\d) ", text()[start.end():], flags=re.M)
    return text()[start.end():start.end() + end.start() if end else None].strip()


def whatsapp_link(question: str) -> str:
    """Opens WhatsApp with the question already typed, addressed to the number in the Knowledge Base."""
    number = re.sub(r"\D", "", re.search(r"\+91[\d ]{10,}", text()).group(0))
    return f"https://wa.me/{number}?text={quote(f'Hi, I asked the Alumnx assistant: {question}')}"
