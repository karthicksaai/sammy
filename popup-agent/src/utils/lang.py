# src/utils/lang.py

from langdetect import detect, DetectorFactory

# make detection deterministic
DetectorFactory.seed = 0


def detect_language(text: str) -> str:
    """
    Detect language code from text using langdetect.
    Returns ISO 639-1 code like 'en', 'fr', or 'unknown' on failure.
    """
    text = (text or "").strip()
    if not text:
        return "unknown"
    try:
        return detect(text)
    except Exception:
        return "unknown"
