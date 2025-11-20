# src/automation/filters.py
import re
NON_POPUP_HINTS = re.compile(r"\b(search|navbar|breadcrumb|footer|header|menu|sitemap)\b", re.I)

def ignore_candidate(candidate) -> bool:
    hay = " ".join([
        candidate.get("inner_text") or "",
        " ".join(candidate.get("classes") or []),
        " ".join(candidate.get("roles") or []),
        " ".join(candidate.get("aria") or [])
    ])
    return bool(NON_POPUP_HINTS.search(hay))
