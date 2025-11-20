# src/collector/heuristics.py
import re
from typing import Dict, Any

KEYWORD_PATTERNS = [
    r"cookie", r"consent", r"gdpr", r"subscribe", r"newsletter",
    r"sign[\s-]?in", r"sign[\s-]?up", r"login", r"promo", r"discount",
    r"notification", r"allow notifications", r"install app", r"open in app",
    r"ad(vert|)s?", r"offer", r"deal", r"limited time"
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
    if candidate.get("has_backdrop"):
        score += 0.3
    if candidate.get("has_close_button"):
        score += 0.2
    if candidate.get("position") in ("modal", "overlay", "fixed-center"):
        score += 0.2
    return min(score, 1.0)

def heuristic_label(candidate: Dict[str, Any]) -> Dict[str, Any]:
    s = heuristic_score(candidate)
    label = "popup" if s >= 0.6 else ("maybe" if s >= 0.4 else "not_popup")
    return {"label": label, "score": s}
