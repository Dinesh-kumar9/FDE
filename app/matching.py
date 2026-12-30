"""Rank jobs against a resume profile. Plain arithmetic, so it can be explained.

score = 60% skills + 25% role + 15% experience. If the user asked for a city, a job
elsewhere loses 25 points, and one that only says "India" loses 5.
"""
import re
from dataclasses import asdict, dataclass, field

from . import skills

WEIGHTS = {"skills": 0.60, "role": 0.25, "experience": 0.15}
STRONG, GOOD, WEAKEST_SHOWN = 65, 45, 30
_SAME = {"developer": "engineer", "dev": "engineer", "programmer": "engineer", "sde": "engineer", "swe": "engineer",
         "ml": "machine learning", "genai": "generative ai", "fde": "forward deployed engineer",
         "fullstack": "full stack", "frontend": "front end", "backend": "back end"}
# Listed as skills by some employers, but no help in telling jobs apart.
_SOFT = {"problem solving", "problem-solving", "communication", "communication skills", "teamwork", "leadership",
         "collaboration", "software development", "software engineering", "english", "ownership",
         "ai", "artificial intelligence"}
UNKNOWN_SKILLS = 0.3          # a job without a skills list ranks below one where 2 of 5 skills match
_IGNORE = {"senior", "junior", "jr", "sr", "lead", "principal", "associate", "staff", "intern", "trainee", "remote",
           "the", "and", "of", "for", "in", "at", "a", "i", "ii", "iii", "with", "to", "hiring", "fresher"}


@dataclass
class Job:
    title: str
    link: str
    company: str = ""
    location: str = ""
    experience: str = ""
    description: str = ""
    skills: list[str] = field(default_factory=list)


@dataclass
class Match:
    title: str
    link: str
    company: str
    location: str
    experience: str
    score: int                # 0 to 100
    label: str                # Strong / Good / Partial match
    matched: list[str]
    missing: list[str]
    notes: list[str]
    points: dict[str, int]    # what the score is made of; always adds up to it

    def as_dict(self) -> dict:
        return asdict(self)


def _words(title: str) -> set[str]:
    words = re.findall(r"[a-z]+", title.lower())
    expanded = " ".join(_SAME.get(w, w) for w in words).split()
    return {w for w in expanded if w not in _IGNORE}


def role_fit(job_title: str, wanted: list[str]) -> float:
    title = _words(job_title)
    if not title:
        return 0.0
    # Dice overlap: 1 for the same title, 0 for nothing in common.
    return max((2 * len(title & w) / (len(title) + len(w)) for w in map(_words, wanted) if w), default=0.0)


def years_required(text: str) -> tuple[float, float] | None:
    """(minimum, maximum) years, or None when the job does not say."""
    text = text.lower()
    if m := re.search(r"(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)", text):
        return float(m.group(1)), float(m.group(2))
    if m := re.search(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:years?|yrs?)", text):
        return float(m.group(1)), float(m.group(1)) + 5
    if re.search(r"\bfreshers?\b|\bentry[- ]level\b", text):
        return 0.0, 1.0
    return None


def experience_fit(years: float, required: tuple[float, float] | None) -> float:
    if required is None:
        return 0.6                                    # unknown: neither reward nor punish much
    low, high = required
    if years < low:
        return max(0.0, 1 - (low - years) / 3)        # three years short scores zero
    if years > high:
        return max(0.3, 1 - (years - high) / 5)       # overqualified matters less
    return 1.0


def score_job(job: Job, profile: dict, target_role: str = "", target_location: str = "") -> Match:
    text = f"{job.title}\n{' , '.join(job.skills)}\n{job.description}"
    have = {s.lower() for s in skills.with_implied(skills.normalise(profile["skills"]))}
    wanted = [s for s in dict.fromkeys(skills.normalise(job.skills) + skills.find(text)) if s.lower() not in _SOFT]
    matched = [s for s in wanted if s.lower() in have]
    missing = [s for s in wanted if s.lower() not in have]

    required = years_required(f"{job.experience}\n{job.description}")
    roles = [target_role] if target_role else [*profile["search_keywords"], *profile["roles"][:2], profile["headline"]]
    parts = {"role": role_fit(job.title, roles),
             "experience": experience_fit(profile["years_experience"], required),
             # The +1 stops a listing that names a single skill from scoring a perfect 100%.
             "skills": len(matched) / (len(wanted) + 1) if wanted else UNKNOWN_SKILLS}
    points = {k: round(100 * WEIGHTS[k] * parts[k]) for k in WEIGHTS}

    notes = []
    if not wanted:
        notes.append("The search result doesn't list skills, so check the job page.")
    if required is None:
        notes.append("Experience needed isn't stated.")
    elif profile["years_experience"] < required[0]:
        notes.append(f"Asks for {required[0]:g}+ years; your resume shows about {profile['years_experience']:g}.")
    if target_location and not place_fits(target_location, job.location):
        if re.sub(r"\(.*?\)|india|[\s,/]", "", job.location, flags=re.I):
            notes.append(f"Based in {job.location}, not {target_location}.")
            points["location"] = -25
        else:
            notes.append("The listing doesn't name a city.")
            points["location"] = -5
    score = max(sum(points.values()), 0)
    label = "Strong match" if score >= STRONG else "Good match" if score >= GOOD else "Partial match"
    return Match(job.title, job.link, job.company, job.location, job.experience, score, label,
                 matched[:8], missing[:5], notes, points)


def place_fits(wanted: str, actual: str) -> bool:
    wanted, actual = wanted.lower().strip(), actual.lower()
    same = {"bangalore": "bengaluru", "bombay": "mumbai", "gurgaon": "gurugram"}
    for old, new in same.items():
        wanted, actual = wanted.replace(old, new), actual.replace(old, new)
    return wanted in actual or any(w in actual for w in ("remote", "anywhere", "work from home", "pan india"))


def rank(jobs: list[Job], profile: dict, target_role: str = "", target_location: str = "", top: int = 5) -> list[Match]:
    """Best first. For equal scores the person's own city wins, then the portal's order. Poor matches are left out."""
    home = profile.get("location") or ""
    matches = [score_job(job, profile, target_role, target_location) for job in unique(jobs)]
    matches.sort(key=lambda m: (-m.score, not (home and place_fits(home, m.location))))
    return [m for m in matches if m.score >= WEAKEST_SHOWN][:top]


def unique(jobs: list[Job]) -> list[Job]:
    seen: set[str] = set()
    out = []
    for job in jobs:
        keys = {job.link.rstrip("/").lower(), f"{job.title}|{job.company}|{job.location}".lower() if job.company else ""}
        keys.discard("")
        if not keys & seen:
            out.append(job)
        seen |= keys
    return out
