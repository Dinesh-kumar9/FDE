"""Download the Alumnx Knowledge Base and save it as clean Markdown.

Usage: python scripts/sync_kb.py
Run this whenever Alumnx edits the document, then redeploy (or restart).
"""
import re
import sys
import urllib.request
from pathlib import Path

DOC_ID = "12lz4L7rbOod86ouZ_ir5pd_uwySbnuw6uUKwNaZcd84"
URL = f"https://docs.google.com/document/d/{DOC_ID}/export?format=md"
TARGET = Path(__file__).resolve().parent.parent / "kb" / "knowledge_base.md"


def clean(raw: str) -> str:
    text = raw.replace("\r\n", "\n").lstrip("\ufeff")
    text = re.sub(r"^\[image\d+\]:.*$", "", text, flags=re.M)         # embedded pictures
    text = re.sub(r"!\[[^\]]*\](\[[^\]]*\]|\([^)]*\))", "", text)
    text = re.sub(r"\\([.\-+&|()\[\]#*_~!>])", r"\1", text)           # Google's escapes
    text = re.sub(r"^(#+) \*\*(.+?)\*\*\s*$", r"\1 \2", text, flags=re.M)
    text = re.sub(r"^(#+ \d+(?:\.\d+)?)\.?\s+", r"\1 ", text, flags=re.M)
    text = re.sub(r"[ \t]+$", "", text, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def main() -> int:
    with urllib.request.urlopen(URL, timeout=30) as response:
        text = clean(response.read().decode("utf-8"))
    sections = re.findall(r"^(?:# (\d)|## (\d\.\d)) .+$", text, flags=re.M)
    if len(text) < 5000 or len(sections) < 6:
        print("The download does not look like the Knowledge Base. Kept the old file.")
        return 1
    TARGET.parent.mkdir(exist_ok=True)
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print(f"Saved {len(text):,} characters and {len(sections)} numbered sections to {TARGET.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
