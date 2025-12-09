# src/collector/heuristics.py
import re
from typing import Dict, Any

KEYWORD_PATTERNS = [
    r"cookie", r"cookies", r"cookies policy", r"cookies policy page",
    r"accept all cookies", r"accept only essential cookies",
    r"essential cookies", r"non-essential cookies",
    r"consent", r"gdpr", r"privacy policy",
    r"we use cookies",

    r"subscribe", r"subscription", r"newsletter",
    r"sign[\s-]?in", r"sign[\s-]?up", r"login", r"log in",
    r"continue with google", r"continue with facebook",
    r"create account", r"register",

    r"promo", r"promotion", r"discount", r"offer", r"deal",
    r"limited time", r"special offer", r"flash sale",

    r"notification", r"allow notifications", r"enable notifications",
    r"install app", r"download app", r"get the app", r"open in app",

    r"age verification", r"are you over", r"18\+", r"21\+",

    r"survey", r"feedback", r"rate us", r"review",
]
KEYWORD_RE = re.compile("|".join(KEYWORD_PATTERNS), re.I)

def heuristic_score(candidate: Dict[str, Any]) -> float:
    text = (candidate.get("inner_text") or "") + " " + (candidate.get("aria_label") or "")
    classes = " ".join(candidate.get("classes") or [])
    attrs = " ".join([f"{k}={v}" for k, v in (candidate.get("attrs") or {}).items()])
    hay = " ".join([text, classes, attrs])
    score = 0.0
    if KEYWORD_RE.search(hay):
        score += 0.5

    # boosted structural cues
    if candidate.get("has_backdrop"):
        score += 0.4  # was 0.3

    if candidate.get("has_close_button"):
        score += 0.3  # was 0.2

    if candidate.get("position") in ("modal", "overlay", "fixed-center"):
        score += 0.2

    return min(score, 1.0)

def heuristic_label(candidate: Dict[str, Any]) -> Dict[str, Any]:
    s = heuristic_score(candidate)
    label = "popup" if s >= 0.6 else ("maybe" if s >= 0.4 else "not_popup")
    return {"label": label, "score": s}
