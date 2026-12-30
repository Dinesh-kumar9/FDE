"""Which week of the AI FDE Accelerator covers a skill.

Read from the curriculum table in the Knowledge Base, so it stays right when
Alumnx edits the document.
"""
import re
from functools import lru_cache

from . import kb, skills


@lru_cache
def weeks() -> dict[str, int]:
    """{"RAG": 4, ...}, using the first week whose theme or daily topics name the skill."""
    found: dict[str, int] = {}
    for number, row in re.findall(r"^\| \*\*Week (\d)\*\* \|(.+)\|\s*$", kb.text(), flags=re.M):
        topics = row.rsplit("|", 1)[0]  # the last column is the weekly project, not what is taught
        for skill in skills.find(topics):
            found.setdefault(skill, int(number))
    return found


def taught(names: list[str]) -> dict[str, int]:
    return {name: weeks()[name] for name in names if name in weeks()}
