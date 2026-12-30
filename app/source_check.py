"""Check that the exact facts in a reply appear in its sources.

A wrong fee, date or link is the most damaging mistake this agent can make, and
it is also the easiest to catch in plain code. This does not prove a reply is
right; it only proves that no price, date, time, link, email or phone number was
made up.
"""
import re
from itertools import combinations

MONTHS = {name: i for i, name in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}
_MONTH = (r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|(?-i:May)|June?|July?|Aug(?:ust)?|"
          r"Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_DAY_MONTH = re.compile(rf"\b{_DAY}\s+(?:of\s+)?{_MONTH}\b", re.I)
_DAY_RANGE_MONTH = re.compile(rf"\b{_DAY}\s*(?:-|–|to|and|or)\s*{_DAY}\s+{_MONTH}\b", re.I)
_MONTH_DAY = re.compile(rf"\b{_MONTH}\s+{_DAY}\b(?!\s*(?:AM|PM))", re.I)
_MONTH_DAY_RANGE = re.compile(rf"\b{_MONTH}\s+{_DAY}\s*(?:-|–|to|and)\s*{_DAY}\b", re.I)
_MONEY = re.compile(r"(?:₹|\bRs\.?|\bINR|\$|\bUSD)\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|lacs?|L\b|k\b|crores?)?", re.I)
_BIG_NUMBER = re.compile(r"(?<![\d.])\d{1,3}(?:,\d{2,3})+(?![\d])")
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b", re.I)
_TIME_RANGE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:-|–|to)\s*\d{1,2}(?::\d{2})?\s*([ap])\.?m\b", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w/])\+?\d[\d\s-]{8,14}\d(?!\w)")
_LINK = re.compile(r"(?:https?://[^\s<>()\[\]\"'*|]+|(?<![@\w.-])(?:[a-z0-9-]+\.)+(?:com|in|org|io|ai|dev|app|co)\b"
                   r"(?:/[^\s<>()\[\]\"'*|]*)?)", re.I)
_SCALE = {"l": 100_000, "k": 1_000, "c": 10_000_000}


def facts(text: str) -> dict[tuple, str]:
    """Exact facts in the text, as {normalised fact: words as written}."""
    found: dict[tuple, str] = {}

    def add(kind: str, value, match) -> None:
        found.setdefault((kind, value), match.group(0).strip())

    for m in _MONEY.finditer(text):
        if amount := m.group(1).replace(",", "").strip("."):
            scale = _SCALE.get((m.group(2) or " ")[0].lower(), 1)
            add("amount", round(float(amount) * scale, 2), m)
    for m in _BIG_NUMBER.finditer(text):
        add("amount", float(m.group(0).replace(",", "")), m)

    def add_date(day: str, month: str, m) -> None:
        if 1 <= int(day) <= 31:
            add("date", (int(day), MONTHS[month[:3].lower()]), m)
    for m in _DAY_MONTH.finditer(text):
        add_date(m.group(1), m.group(2), m)
    for m in _DAY_RANGE_MONTH.finditer(text):
        add_date(m.group(1), m.group(3), m)
    for m in _MONTH_DAY.finditer(text):
        add_date(m.group(2), m.group(1), m)
    for m in _MONTH_DAY_RANGE.finditer(text):
        add_date(m.group(3), m.group(1), m)

    for pattern in (_TIME, _TIME_RANGE):
        for m in pattern.finditer(text):
            if 1 <= int(m.group(1)) <= 12:
                add("time", (int(m.group(1)) % 12 + (12 if m.group(3).lower() == "p" else 0), int(m.group(2) or 0)), m)
    for m in _EMAIL.finditer(text):
        add("email", m.group(0).lower(), m)
    for m in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) >= 10:
            add("phone", digits[-10:], m)
    for m in _LINK.finditer(_EMAIL.sub(" ", text)):
        link = re.sub(r"^https?://(?:www\.)?|^www\.", "", m.group(0).lower()).rstrip("/.,;:!?")
        add("link", link, m)
    return found


def worked_out(reply: str, sources: str) -> list[str]:
    """Differences between the listed amounts in a reply. Models get simple subtraction wrong; code doesn't."""
    known = facts(sources)
    amounts = sorted({value for kind, value in facts(reply) if kind == "amount" and (kind, value) in known}, reverse=True)
    return [f"{a:,.0f} minus {b:,.0f} is {a - b:,.0f}" for a, b in combinations(amounts[:4], 2)]


def unsupported(reply: str, sources: str) -> list[str]:
    """Facts in the reply that no source contains, as written in the reply."""
    known = set(facts(sources))
    amounts = {value for kind, value in known if kind == "amount"}
    # "₹4,940 more than Standard" is honest arithmetic on two listed prices.
    differences = {round(abs(a - b), 2) for a in amounts for b in amounts}
    return [written for (kind, value), written in facts(reply).items()
            if (kind, value) not in known and not (kind == "amount" and value in differences)]
