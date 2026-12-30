"""After each reply: what was the question about, and how does the user probably feel?

This is an inference, so it is stored apart from what people tell us themselves.
"""
from enum import Enum

from pydantic import BaseModel, ValidationError

from . import prompts
from .config import settings
from .gemini import Gemini, ModelUnavailable, said

Category = Enum("Category", {name: name for name in prompts.CATEGORIES}, type=str)


class Sentiment(str, Enum):
    happy = "happy"
    neutral = "neutral"
    not_happy = "not_happy"


class Label(BaseModel):
    category: Category
    sentiment: Sentiment
    reason: str


def label(gemini: Gemini, history: list[tuple[str, str]], question: str, answer: str, model: str = "") -> Label:
    earlier = "\n".join(f"{role}: {text[:400]}" for role, text in history[-6:])
    reply = gemini.run(
        stage="labelling", model=model or settings.small_model, thinking="minimal", schema=Label.model_json_schema(),
        max_output_tokens=300, system=prompts.LABELLER_SYSTEM,
        contents=[said("user", f"<earlier>\n{earlier}\n</earlier>\n<latest>\nuser: {question[:1500]}\n"
                               f"assistant: {answer[:1500]}\n</latest>")])
    try:
        return Label.model_validate_json(reply.text)
    except ValidationError as exc:
        raise ModelUnavailable("Label was not valid JSON") from exc
