"""Split the Knowledge Base into chunks for search.

The document is already written in small, titled sections, so chunks follow its
headings instead of a fixed size. A chunk is one subsection: one topic, with its
heading path kept so it makes sense on its own. Tables are never cut, because a
fee or a week without its table header is easy to misread. Nothing overlaps,
since no sentence is cut in half.
"""
import re
from dataclasses import dataclass
from functools import lru_cache

from . import kb

SMALLEST = 350      # characters. Shorter pieces join their neighbour in the same section.
LARGEST = 2200      # about 550 tokens. Longer text is split between paragraphs, never inside a table.


@dataclass(frozen=True)
class Chunk:
    number: str     # section number, used for the source shown under a reply
    title: str      # heading path, e.g. "Our programs and curriculum > AI FDE Accelerator > The two plans"
    text: str


@lru_cache
def all_chunks() -> tuple[Chunk, ...]:
    names = kb.sections()
    out: list[Chunk] = []
    for number, name in names.items():
        path = f"{names[number[0]]} > {name}" if "." in number else name
        pieces: list[tuple[str, str]] = []
        for heading, text in _by_heading(kb.passage(number)):
            for part in _by_size(text):
                if pieces and min(len(part), len(pieces[-1][1])) < SMALLEST:
                    before, earlier = pieces[-1]
                    pieces[-1] = (before, f"{earlier}\n\n{heading}\n{part}".replace("\n\n\n", "\n\n"))
                else:
                    pieces.append((heading, part))
        out += [Chunk(number, f"{path} > {heading}" if heading else path, text) for heading, text in pieces]
    return tuple(out)


def _by_heading(text: str) -> list[tuple[str, str]]:
    first, *rest = re.split(r"^#{2,3} (.+)$", text, flags=re.M)
    parts = [("", first), *zip(rest[::2], rest[1::2])]
    return [(heading.strip(), body.strip()) for heading, body in parts if body.strip()]


def _by_size(text: str) -> list[str]:
    parts = [""]
    for block in re.split(r"\n\s*\n", text):  # a table has no blank lines, so it is always one block
        if parts[-1] and len(parts[-1]) + len(block) > LARGEST:
            parts.append("")
        parts[-1] = f"{parts[-1]}\n\n{block}".strip()
    return parts
