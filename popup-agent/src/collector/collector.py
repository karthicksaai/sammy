#!/usr/bin/env python3
"""
collector.py - multiprocessing + SQLite version

Features:
 - Multiprocessing (ProcessPool) to parallelize crawling across URLs
 - Each worker creates its own Playwright instance (Chromium) and context
 - Per-page artifacts: element HTML snippets, JSON metadata
 - SQLite manifest (WAL mode) to index results safely across workers
 - Heuristics to reduce false positives (skip sticky navbars/footers, require backdrop/close for overlays)
 - Timeout/load improvements (domcontentloaded + best-effort load wait)
"""

from __future__ import annotations
import argparse
import csv
import json
import math
import os
import re
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone
from multiprocessing import Pool, cpu_count
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import orjson

# playwright import is done inside worker to avoid forking issues with Playwright objects

# ---------- Config defaults ----------
DEFAULT_WORKERS = 4
DESKTOP_VIEWPORT = {"width": 1366, "height": 900}
MOBILE_CHOICES = ["Galaxy S9+", "Galaxy S8", "Galaxy S5", "Pixel 5"]
MAX_CANDIDATES = 300
DEFAULT_TIMEOUT_MS = 60000
WAIT_AFTER_LOAD = 1.0
RETRY_GOTO = 2

# KEYWORD PATTERNS (comprehensive multilingual)
KEYWORD_PATTERNS = {
    "cookie_consent": re.compile(r"\b(cookie|cookies|consent|gdpr|privacy|accept|agree|accept\s+all|reject\s+all)\b", re.I),
    "newsletter_signup": re.compile(r"\b(subscribe|newsletter|sign\s*up|join\s+our|get\s+updates|email\s+signup|stay\s+updated)\b", re.I),
    "login_block": re.compile(r"\b(sign\s*in|log\s*in|connexion|anmelden|register|create\s+account|member\s+login|account\s+required)\b", re.I),
    "install_app_promo": re.compile(r"\b(install\s+app|download\s+app|get\s+the\s+app|get\s+it\s+on|app\s+store|google\s+play|download\s+now|mobile\s+app)\b", re.I),
    "notification_prompt": re.compile(r"\b(notification|enable\s+notifications|allow\s+notifications|push\s+notification|turn\s+on\s+notifications)\b", re.I),
    "age_gate": re.compile(r"\b(age|18\+|21\+|verify\s+your\s+age|date\s+of\s+birth|are\s+you|age\s+verification)\b", re.I),
    "interstitial_overlay": re.compile(r"\b(continue\s+to\s+site|skip|advertisement|sponsored|continue\s+reading|ad)\b", re.I),
    "chat_widget": re.compile(r"\b(chat|message\s+us|live\s+support|help|support|need\s+help|contact\s+us|ask\s+us|chat\s+now|live\s+chat)\b", re.I),
    "video_player": re.compile(r"\b(watch|play|video|autoplay|unmute|sound\s+on|turn\s+on\s+sound|enable\s+audio|replay)\b", re.I),
    "promotion": re.compile(r"\b(sale|discount|offer|limited\s+time|deal|promo|save|%\s*off|special\s+offer|exclusive|flash\s+sale)\b", re.I),
    "survey_feedback": re.compile(r"\b(survey|feedback|rate\s+us|review|satisfaction|how\s+are\s+we\s+doing|tell\s+us|your\s+opinion)\b", re.I),
    "social_share": re.compile(r"\b(follow\s+us|share|like\s+us|tweet|facebook|instagram|social|connect|join\s+us\s+on)\b", re.I),
    "paywall": re.compile(r"\b(subscribe|subscription|premium|unlock|members?\s+only|exclusive|paid|upgrade|full\s+access)\b", re.I),
    "location_prompt": re.compile(r"\b(location|allow\s+location|find\s+store|nearest|your\s+location|enable\s+location|geo|where\s+are\s+you)\b", re.I),
    "language_selector": re.compile(r"\b(language|idioma|langue|sprache|select\s+country|select\s+region|change\s+language)\b", re.I),
    "popup_modal": re.compile(r"\b(popup|modal|close|dismiss|got\s+it|okay|ok|no\s+thanks|maybe\s+later)\b", re.I),
    "email_capture": re.compile(r"\b(email|e-mail|enter\s+your\s+email|email\s+address|@|your\s+email)\b", re.I),
    "exit_intent": re.compile(r"\b(wait|before\s+you\s+go|don't\s+leave|leaving|stay|come\s+back)\b", re.I),
    "countdown_urgency": re.compile(r"\b(hurry|limited|ends\s+soon|today\s+only|now|urgent|last\s+chance|expires)\b", re.I),
}


# ---------- Utility helpers ----------
def ensure_dir(p: str) -> None:
    os.makedirs(p, exist_ok=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hostname(url: str) -> str:
    try:
        return urlparse(url).hostname or "unknown"
    except Exception:
        return "unknown"


def sanitize_filename(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)

# ---------- Page interaction helpers ----------

async def basic_interactions(page) -> None:
    """
    Perform simple user-like interactions to trigger popups:
    - wait for content
    - scroll down and up
    - optionally click common buttons (e.g. Accept)
    """
    try:
        # wait for initial content to settle
        await page.wait_for_timeout(3000)  # 3 seconds

        # scroll down
        await page.mouse.wheel(0, 2000)
        await page.wait_for_timeout(1000)

        # scroll up
        await page.mouse.wheel(0, -2000)
        await page.wait_for_timeout(1000)

        # OPTIONAL: click a generic "Accept" button if present
        try:
            btn = await page.query_selector("button:has-text('Accept')")
            if btn:
                await btn.click()
                await page.wait_for_timeout(1000)
        except Exception:
            # ignore if selector not found or click fails
            pass

    except Exception:
        # never let interaction errors kill the crawl
        return

def basic_interactions_sync(page) -> None:
    """
    Synchronous variant of basic_interactions for sync_playwright usage.
    Best-effort, non-fatal.
    """
    try:
        page.wait_for_timeout(3000)  # 3s
        page.mouse.wheel(0, 2000)
        page.wait_for_timeout(1000)
        page.mouse.wheel(0, -2000)
        page.wait_for_timeout(1000)
        try:
            btn = page.query_selector("button:has-text('Accept')")
            if btn:
                btn.click()
                page.wait_for_timeout(1000)
        except Exception:
            pass
    except Exception:
        return

# ---------- JS for candidate extraction (no f-string interpolation) ----------
EVALUATE_CANDIDATES_JS = """
() => {
  const results = [];
  const vw = window.innerWidth || document.documentElement.clientWidth;
  const vh = window.innerHeight || document.documentElement.clientHeight;

  function cssPath(el) {
    if (!el) return '';
    if (el.id) return '#' + CSS.escape(el.id);
    const parts = [];
    let cur = el;
    let depth = 0;
    while (cur && cur.nodeType === 1 && depth < 8) {
      let seg = cur.nodeName.toLowerCase();
      if (cur.classList && cur.classList.length) {
        seg += '.' + Array.from(cur.classList).slice(0, 2).map(c => CSS.escape(c)).join('.');
      }
      let nth = 1;
      let sib = cur;
      while ((sib = sib.previousElementSibling)) {
        if (sib.nodeName === cur.nodeName) nth++;
      }
      seg += ':nth-of-type(' + nth + ')';
      parts.unshift(seg);
      if (cur.parentElement && cur.parentElement.id) {
        parts.unshift('#' + CSS.escape(cur.parentElement.id));
        break;
      }
      cur = cur.parentElement;
      depth++;
    }
    return parts.join(' > ');
  }

  function xpathForElement(el) {
    if (!el) return '';
    const segs = [];
    for (; el && el.nodeType === 1; el = el.parentNode) {
      if (!el.nodeName) continue;
      let i = 1;
      for (let sib = el.previousSibling; sib; sib = sib.previousSibling) {
        if (sib.nodeType === 1 && sib.nodeName === el.nodeName) i++;
      }
      segs.unshift(el.nodeName.toLowerCase() + '[' + i + ']');
    }
    return '/' + segs.join('/');
  }

  const els = Array.from(document.querySelectorAll('body *'));
  for (const el of els) {
    try {
      const cs = getComputedStyle(el);
      if (!cs) continue;
      if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') continue;
      const rect = el.getBoundingClientRect();
      const area = Math.max(0, rect.width * rect.height);
      // LOWERED THRESHOLD: 500px instead of 4000px to catch smaller distractions
      if (!isFinite(area) || area < 500) continue;

      const pos = cs.position || '';
      const z = parseInt(cs.zIndex, 10);
      const zIndex = isNaN(z) ? 0 : z;
      const coverage = Math.min(1, Math.max(rect.width / vw, rect.height / vh));
      const areaRatio = Math.min(1, (rect.width * rect.height) / (vw * vh));

      // Check for suspicious CSS classes/IDs (common distraction patterns)
      const classStr = Array.from(el.classList).join(' ').toLowerCase();
      const idStr = (el.id || '').toLowerCase();
      const suspiciousPattern = /(modal|popup|overlay|dialog|toast|snackbar|banner|interstitial|lightbox|drawer|sidebar|chat|widget|notification|alert|consent|cookie|promo|advertisement|ad-|advert)/;
      const hasSuspiciousClass = suspiciousPattern.test(classStr) || suspiciousPattern.test(idStr);

      // Check for ARIA roles indicating dialogs/modals
      const role = el.getAttribute('role');
      const ariaModal = el.getAttribute('aria-modal');
      const isAriaDialog = role === 'dialog' || role === 'alertdialog' || ariaModal === 'true';

      // Check if element is an iframe (often used for chat widgets/ads)
      const isIframe = el.tagName.toLowerCase() === 'iframe';

      // Check for backdrop sibling (dimming overlay)
      let hasBackdropSibling = false;
      if (el.parentElement) {
        for (const sibling of el.parentElement.children) {
          if (sibling !== el) {
            try {
              const sibCs = getComputedStyle(sibling);
              const sibBg = sibCs.backgroundColor;
              // Check for semi-transparent black backdrop
              if (sibBg && /rgba?\\(\\s*0\\s*,\\s*0\\s*,\\s*0\\s*,\\s*0\\.[3-9]/.test(sibBg)) {
                hasBackdropSibling = true;
                break;
              }
            } catch(e) {}
          }
        }
      }

      // Detect floating corner elements (chat widgets)
      const isCornerFloat = (
        (pos === 'fixed' || pos === 'sticky') &&
        area >= 500 &&
        (
          // Bottom-right corner
          (rect.x + rect.width > vw * 0.85 && rect.y + rect.height > vh * 0.7) ||
          // Bottom-left corner
          (rect.x < vw * 0.15 && rect.y + rect.height > vh * 0.7) ||
          // Top-right corner
          (rect.x + rect.width > vw * 0.85 && rect.y < vh * 0.3) ||
          // Top-left corner
          (rect.x < vw * 0.15 && rect.y < vh * 0.3)
        )
      );

      // EXPANDED OVERLAY DETECTION (much more permissive)
      const mightOverlay = (
        // Original fixed/sticky overlays (relaxed thresholds)
        (pos === 'fixed' || pos === 'sticky') &&
        (areaRatio >= 0.15 || coverage >= 0.3 || zIndex >= 500)
      ) || (
        // Absolute positioned with moderate z-index (relaxed)
        pos === 'absolute' && zIndex >= 100 && areaRatio >= 0.15
      ) || (
        // Corner floating elements (chat widgets, help buttons)
        isCornerFloat
      ) || (
        // Iframes (chat widgets, ads)
        isIframe && (pos === 'fixed' || pos === 'sticky' || pos === 'absolute')
      ) || (
        // ARIA dialog/modal roles
        isAriaDialog
      ) || (
        // Suspicious CSS classes/IDs
        hasSuspiciousClass && (pos === 'fixed' || pos === 'sticky' || pos === 'absolute') && area >= 500
      ) || (
        // Elements with backdrop siblings
        hasBackdropSibling && (pos === 'fixed' || pos === 'sticky' || pos === 'absolute')
      ) || (
        // Top/bottom bars (don't exclude, just include for scoring)
        (pos === 'fixed' || pos === 'sticky') &&
        rect.width >= vw * 0.5 &&
        (rect.y <= 150 || (rect.y + rect.height) >= (vh - 150))
      );

      if (!mightOverlay) continue;

      const text = (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 2000);
      const hasBackdrop = (
        (cs.backgroundColor && /rgba?\\(/.test(cs.backgroundColor)) ||
        (parseFloat(cs.opacity || '1') < 1)
      );

      let outer = '';
      try { outer = el.outerHTML ? el.outerHTML.slice(0, 2000) : ''; } catch(e) { outer = ''; }

      const attrs = {};
      try { for (const a of el.attributes) attrs[a.name] = a.value; } catch(e) {}

      results.push({
        tag: el.tagName.toLowerCase(),
        selector: cssPath(el),
        xpath: xpathForElement(el),
        rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
        position: pos,
        zIndex: zIndex,
        opacity: parseFloat(cs.opacity || '1'),
        backgroundColor: cs.backgroundColor,
        areaRatio: areaRatio,
        coverage: coverage,
        hasBackdrop: hasBackdrop,
        hasSuspiciousClass: hasSuspiciousClass,
        hasBackdropSibling: hasBackdropSibling,
        isAriaDialog: isAriaDialog,
        isIframe: isIframe,
        isCornerFloat: isCornerFloat,
        classList: Array.from(el.classList),
        text: text,
        outerHTML_snippet: outer,
        attributes: attrs
      });

      if (results.length >= %d) break;
    } catch (e) {
      continue;
    }
  }
  return { vw, vh, results };
}
""" % (MAX_CANDIDATES)


# ---------- Heuristic labeling ----------
def heuristic_label(text: str, meta: dict, vw: float, vh: float) -> Tuple[str, float, List[str]]:
    text = (text or "").lower()
    hits: List[str] = []
    for label, rx in KEYWORD_PATTERNS.items():
        if rx.search(text):
            hits.append(label)

    rect = meta.get("rect", {})
    w = float(rect.get("width", 0.0))
    h = float(rect.get("height", 0.0))
    x = float(rect.get("x", 0.0))
    y = float(rect.get("y", 0.0))
    area_ratio = float(meta.get("areaRatio", 0.0))
    pos = meta.get("position", "")
    z = int(meta.get("zIndex", 0))
    has_backdrop = bool(meta.get("hasBackdrop", False))
    
    # NEW: Enhanced detection flags from JavaScript
    has_suspicious_class = bool(meta.get("hasSuspiciousClass", False))
    has_backdrop_sibling = bool(meta.get("hasBackdropSibling", False))
    is_aria_dialog = bool(meta.get("isAriaDialog", False))
    is_iframe = bool(meta.get("isIframe", False))
    is_corner_float = bool(meta.get("isCornerFloat", False))
    classList = meta.get("classList", [])

    centerish = (abs((x + w / 2) - vw / 2) <= vw * 0.25) and (abs((y + h / 2) - vh / 2) <= vh * 0.25)
    full_like = area_ratio >= 0.6 or (w >= vw * 0.8 and h >= vh * 0.8)
    banner_top = pos in ("fixed", "sticky") and y <= 150 and h <= vh * 0.35 and w >= vw * 0.5
    banner_bottom = pos in ("fixed", "sticky") and (y + h) >= (vh - 150) and h <= vh * 0.35 and w >= vw * 0.5

    # Enhanced scoring with new signals
    score = 0.0
    if z >= 1000: score += 0.6
    elif z >= 500: score += 0.4
    elif z >= 100: score += 0.2
    
    if centerish: score += 0.5
    if full_like: score += 0.8
    if banner_top or banner_bottom: score += 0.5
    if has_backdrop: score += 0.4
    if has_backdrop_sibling: score += 0.5  # NEW
    if area_ratio >= 0.3: score += 0.3
    
    # NEW: Bonus scores for new detection signals
    if has_suspicious_class: score += 0.6
    if is_aria_dialog: score += 0.7
    if is_corner_float: score += 0.5
    if is_iframe and pos in ("fixed", "sticky"): score += 0.4

    # Detect close hints
    close_hint = False
    if meta.get("text"):
        t = (meta.get("text") or "").lower()
        if re.search(r"\b(close|dismiss|got it|okay|ok|no thanks|accept|agree|skip|continue|maybe later|×|x)\b", t):
            close_hint = True
    
    # Check classList for additional hints
    class_str = " ".join(classList).lower()
    if any(term in class_str for term in ["close", "dismiss", "modal", "dialog", "popup", "overlay"]):
        close_hint = True

    # Enhanced labeling logic with priority order
    label = None
    
    # High-priority: ARIA dialogs and suspicious classes
    if is_aria_dialog:
        if "cookie_consent" in hits:
            label = "cookie_consent"
        elif "login_block" in hits:
            label = "login_block"
        else:
            label = "popup_modal"
    
    # Cookie consent (high priority)
    elif "cookie_consent" in hits:
        label = "cookie_consent"
    
    # Full-page overlays
    elif full_like and ("interstitial_overlay" in hits or "popup_modal" in hits):
        label = "interstitial_overlay"
    
    # Chat widgets (corner floats)
    elif is_corner_float or "chat_widget" in hits:
        label = "chat_widget"
    
    # Video players
    elif "video_player" in hits:
        label = "video_player"
    
    # Position-based banners
    elif banner_top:
        # Check if it's a promo/app install banner at top
        if "install_app_promo" in hits:
            label = "install_app_promo"
        elif "promotion" in hits:
            label = "promotion"
        else:
            label = "sticky_banner_top"
    elif banner_bottom:
        # Check if it's a promo/app install banner at bottom
        if "install_app_promo" in hits:
            label = "install_app_promo"
        elif "promotion" in hits:
            label = "promotion"
        else:
            label = "sticky_banner_bottom"
    
    # Specific distraction types
    elif "newsletter_signup" in hits or "email_capture" in hits:
        label = "newsletter_signup"
    elif "login_block" in hits:
        label = "login_block"
    elif "install_app_promo" in hits:
        label = "install_app_promo"
    elif "notification_prompt" in hits:
        label = "notification_prompt"
    elif "age_gate" in hits:
        label = "age_gate"
    elif "paywall" in hits:
        label = "paywall"
    elif "survey_feedback" in hits:
        label = "survey_feedback"
    elif "promotion" in hits:
        label = "promotion"
    elif "social_share" in hits:
        label = "social_share"
    elif "location_prompt" in hits:
        label = "location_prompt"
    elif "language_selector" in hits:
        label = "language_selector"
    elif "exit_intent" in hits:
        label = "exit_intent"
    elif "countdown_urgency" in hits:
        label = "promotion"  # urgency usually related to promotions
    elif "popup_modal" in hits:
        label = "popup_modal"
    
    # Generic full-like centered overlays
    elif full_like and centerish:
        label = "interstitial_overlay"
    
    # Use first keyword hit if no specific label matched
    if not label and hits:
        label = hits[0]

    # Fallback: Use structural signals even without text hints
    if not label:
        if is_aria_dialog or has_backdrop_sibling:
            label = "popup_modal"
        elif full_like and (has_backdrop or close_hint or centerish or z >= 1000):
            label = "interstitial_overlay"
        elif is_corner_float:
            label = "chat_widget"
        elif is_iframe and pos in ("fixed", "sticky"):
            label = "chat_widget"  # Assume fixed iframes are chat widgets
        elif has_suspicious_class and (pos in ("fixed", "sticky") or z >= 100):
            label = "popup_modal"
        elif banner_top:
            label = "sticky_banner_top"
        elif banner_bottom:
            label = "sticky_banner_bottom"

    keywords = [k for k, rx in KEYWORD_PATTERNS.items() if rx.search(text)]
    return label or "other", float(min(1.0, score)), keywords


# ---------- Helpers for element capture ----------
def capture_element_assets(page, candidate: dict, base_path: str) -> dict:
    """Capture element HTML snippet for analysis"""
    el_html_path = None
    try:
        outer_html = candidate.get("outerHTML_snippet") or (candidate.get("text") or "")[:200]
        el_html_path = f"{base_path}.el.html"
        with open(el_html_path, "w", encoding="utf-8") as fh:
            fh.write(outer_html)
    except Exception:
        el_html_path = None

    candidate["element_html_path"] = os.path.abspath(el_html_path) if el_html_path else None
    return candidate


# ---------- Single-page collection routine (executed inside each worker) ----------
def collect_one_page(task: Tuple[str, str, str, int, str]) -> Dict[str, Any]:
    """
    Worker entry point for a single (url, profile).
    task contains: (url, profile, outdir, timeout_ms, db_path)
    """
    url, profile, outdir, timeout_ms, db_path = task

    # Import Playwright inside worker (to avoid issues with forking)
    try:
        from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    except Exception as e:
        return {"error": f"playwright import failed: {e}", "url": url, "profile": profile}

    start_time = time.time()
    record_id = str(uuid.uuid4())
    try:
        p = sync_playwright().start()
        browser = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
        # build context
        if profile == "mobile":
            dev = None
            for name in MOBILE_CHOICES:
                try:
                    dev = p.devices[name]
                    break
                except Exception:
                    continue
            if dev is None:
                dev = {
                    "viewport": {"width": 390, "height": 844},
                    "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1",
                    "device_scale_factor": 3,
                    "is_mobile": True,
                    "has_touch": True,
                }
            context = browser.new_context(**dev, locale="en-US")
        else:
            context = browser.new_context(viewport=DESKTOP_VIEWPORT, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36", locale="en-US")

        page = context.new_page()
        page.set_default_timeout(timeout_ms)
    except Exception as e:
        return {"error": f"playwright start failed: {e}", "url": url, "profile": profile}

    try:
        # navigate with retry and robust waiting
        last_exc = None
        for attempt in range(1, RETRY_GOTO + 2):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    page.wait_for_load_state("load", timeout=min(timeout_ms, 15000))
                except Exception:
                    # best-effort; continue
                    pass
                last_exc = None
                break
            except Exception as e:
                last_exc = e
                if attempt <= RETRY_GOTO:
                    time.sleep(1.0 * attempt)
                    continue
                else:
                    raise

        # scroll to stimulate lazy-loaded overlays
        try:
            for _ in range(4):
                page.evaluate("() => window.scrollBy(0, Math.floor(window.innerHeight * 0.6))")
                page.wait_for_timeout(300)
        except Exception:
            pass
        page.wait_for_timeout(int(WAIT_AFTER_LOAD * 1000))

        # Scroll back to top to ensure element coordinates align with viewport
        try:
            page.evaluate("() => window.scrollTo(0, 0)")
            page.wait_for_timeout(200)
        except Exception:
            pass

        # perform basic user-like interactions to trigger popups (sync)
        try:
            basic_interactions_sync(page)
        except Exception:
            pass

        # evaluate candidates in page
        ev = page.evaluate(EVALUATE_CANDIDATES_JS)
        vw, vh = int(ev.get("vw", DESKTOP_VIEWPORT["width"])), int(ev.get("vh", DESKTOP_VIEWPORT["height"]))
        device_pixel_ratio = float(page.evaluate("() => window.devicePixelRatio || 1"))
        candidates = []
        for c in ev.get("results", []):
            label, score, kw = heuristic_label(c.get("text", ""), c, vw, vh)
            c["heuristic_label"] = label
            c["heuristic_score"] = score
            c["keywords"] = kw
            candidates.append(c)

        # storage paths
        host_dir = os.path.join(outdir, sanitize_filename(hostname(url)))
        ensure_dir(host_dir)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = os.path.join(host_dir, sanitize_filename(f"{ts}-{profile}-{record_id}"))

        html = page.content()

        # capture element-level HTML snippets
        for idx, c in enumerate(candidates):
            el_base = f"{base}.cand-{idx}"
            try:
                capture_element_assets(page, c, el_base)
            except Exception:
                pass

        # build record and write JSON
        record = {
            "record_id": record_id,
            "metadata": {
                "url": url,
                "timestamp": now_iso(),
                "profile": profile,
                "user_agent": page.evaluate("() => navigator.userAgent"),
                "language": page.evaluate("() => navigator.language || document.documentElement.lang || ''"),
                "viewport": {"width": vw, "height": vh},
                "device_pixel_ratio": device_pixel_ratio,
                "elapsed_sec": round(time.time() - start_time, 2),
                "collector_version": "v0.7-no-screenshots",
            },
            "page": {
                "html": html,
            },
            "candidates": candidates,
        }
        json_path = f"{base}.json"
        with open(json_path, "wb") as fh:
            fh.write(orjson.dumps(record, option=orjson.OPT_INDENT_2))

        # close page/context/browser
        try:
            page.close()
        except Exception:
            pass
        try:
            context.close()
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass

        # Insert manifest row into SQLite (with retry on busy)
        try:
            conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)  # autocommit
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            cur = conn.cursor()
            top_labels = {}
            for c in candidates:
                lab = c.get("heuristic_label", "other")
                top_labels[lab] = top_labels.get(lab, 0) + 1
            cur.execute("""INSERT OR REPLACE INTO manifest
                (record_id,url,profile,timestamp,json_path,screenshot_path,num_candidates,top_labels,elapsed_sec)
                VALUES (?,?,?,?,?,?,?,?,?);
            """, (
                record_id,
                url,
                profile,
                record["metadata"]["timestamp"],
                os.path.abspath(json_path),
                None,  # No screenshot path
                len(candidates),
                json.dumps(top_labels, ensure_ascii=False),
                record["metadata"]["elapsed_sec"],
            ))
            conn.commit();
            conn.close();
        except Exception as e:
            # best-effort: if DB insertion fails, write a small .manifest.log
            try:
                with open(os.path.join(host_dir, "manifest_error.log"), "a", encoding="utf-8") as fh:
                    fh.write(f"{now_iso()} | {url} | {profile} | db_error: {e}\n")
            except Exception:
                pass

        return {"record_id": record_id, "url": url, "profile": profile, "json": json_path, "num_candidates": len(candidates)}
    except Exception as ex:
        # attempt cleanup of Playwright
        try:
            page.close()
        except Exception:
            pass
        try:
            context.close()
        except Exception:
            pass
        try:
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass
        return {"error": str(ex), "url": url, "profile": profile}
    

# ---------- SQLite manifest initialization ----------
def init_sqlite(db_path: str):
    ensure_dir(os.path.dirname(os.path.abspath(db_path)) or ".")
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS manifest (
        record_id TEXT PRIMARY KEY,
        url TEXT,
        profile TEXT,
        timestamp TEXT,
        json_path TEXT,
        screenshot_path TEXT,
        num_candidates INTEGER,
        top_labels TEXT,
        elapsed_sec REAL
    );
    """)
    conn.commit()
    conn.close()


# ---------- Top-level runner that spawns worker pool ----------
def run_parallel(urls: List[str], outdir: str, workers: int, timeout_ms: int, profiles: List[str], db_path: str):
    ensure_dir(outdir)
    init_sqlite(db_path)

    # Build tasks: one task per (url,profile)
    tasks = []
    for url in urls:
        for profile in profiles:
            tasks.append((url, profile, outdir, timeout_ms, db_path))

    # Worker pool
    workers = max(1, min(workers, len(tasks)))
    print(f"[INFO] Starting pool workers={workers} tasks={len(tasks)}")
    results = []
    with Pool(processes=workers) as pool:
        # imap_unordered yields results as they come
        for res in pool.imap_unordered(collect_one_page, tasks):
            if isinstance(res, dict) and res.get("error"):
                print(f"[ERROR] {res.get('url')} ({res.get('profile')}): {res.get('error')}")
            else:
                print(f"[OK] {res.get('url')} ({res.get('profile')}) -> candidates={res.get('num_candidates')}")
            results.append(res)
    return results


# ---------- CLI ----------
def parse_args():
    ap = argparse.ArgumentParser(description="Parallel collector with SQLite manifest")
    ap.add_argument("--url", type=str, help="Single URL to collect")
    ap.add_argument("--urls-file", type=str, help="File with one URL per line")
    ap.add_argument("--outdir", type=str, default="./data")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    ap.add_argument("--timeout-ms", type=int, default=DEFAULT_TIMEOUT_MS)
    ap.add_argument("--profiles", type=str, default="desktop,mobile", help="Comma-separated profiles")
    ap.add_argument("--db-path", type=str, default="./data/collector_manifest.sqlite3")
    return ap.parse_args()


if __name__ == "__main__":
    args = parse_args()
    urls: List[str] = []
    if args.url:
        urls = [args.url.strip()]
    elif args.urls_file and os.path.exists(args.urls_file):
        with open(args.urls_file, "r", encoding="utf-8") as fh:
            urls = [line.strip() for line in fh if line.strip() and not line.strip().startswith("#")]
    else:
        print("Provide --url or --urls-file")
        sys.exit(2)

    profiles = [p.strip().lower() for p in (args.profiles or "").split(",") if p.strip()]
    profiles = [p for p in profiles if p in ("desktop", "mobile")] or ["desktop", "mobile"]

    run_parallel(urls=urls, outdir=args.outdir, workers=args.workers, timeout_ms=args.timeout_ms, profiles=profiles, db_path=args.db_path)

# --- add near bottom of src/collector/collector.py ---

def run_parallel_collect(urls, outdir, db_path, profiles, workers, timeout_ms=45000):
    """
    Thin adapter so pipelines.collect can call the collector without caring about internals.
    urls: list[str]
    outdir: str - base output dir like 'data/raw'
    db_path: str - 'data/sqlite/collector_manifest.sqlite3'
    profiles: list[str] - e.g., ['desktop', 'mobile']
    workers: int
    """
    # if your original file already has a function that starts the multiprocessing crawl,
    # call it here. For example, if it’s named main_parallel or run_parallel:
    return run_parallel(
        urls=urls,
        outdir=outdir,
        db_path=db_path,
        profiles=profiles,
        workers=workers,
        timeout_ms=timeout_ms,
    )
