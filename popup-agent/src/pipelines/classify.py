# src/pipelines/classify.py

import argparse
import sys
from pathlib import Path

from src.utils.io import read_json, write_json
from src.utils.lang import detect_language
from src.collector.heuristics import heuristic_label
from src.automation.filters import ignore_candidate


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--in-dir", default="data/raw")
    p.add_argument("--out-dir", default="data/decisions")
    p.add_argument("--min-score", type=float, default=0.6)
    p.add_argument("--use-llm", action="store_true", help="send 'maybe' to LLM")
    return p.parse_args()


def iter_candidate_files(in_dir: Path):
    for host_dir in in_dir.glob("*"):
        if host_dir.is_dir():
            for page_json in host_dir.glob("*.json"):
                yield host_dir.name, page_json


def main():
    args = parse_args()
    in_dir = Path(args.in_dir)
    out_dir = Path(args.out_dir)

    for host, page_path in iter_candidate_files(in_dir):
        page = read_json(str(page_path))
        decisions = []

        for cand in page.get("candidates", []):
            # 1) ignore obvious non‑popups (search bars, nav, etc.)
            if ignore_candidate(cand):
                continue

            # 2) detect language of candidate text (for analysis/debug)
            text = cand.get("text") or cand.get("inner_text") or ""
            lang = detect_language(text)
            cand["lang"] = lang  # stored in decisions JSON for later inspection

            # 3) prefer JS heuristic label/score if present in candidate
            js_label = cand.get("heuristic_label")
            js_score = cand.get("heuristic_score")

            if js_label is not None and js_score is not None:
                label = str(js_label)
                score = float(js_score)
            else:
                # fall back to Python heuristic if JS fields missing
                result = heuristic_label(cand)
                label = result["label"]
                score = result["score"]

            # 4) map labels to final popup decision
            if label in ("cookie_consent", "paywall", "interstitial_overlay"):
                final_label = "popup"
            elif label in ("not_popup", "background"):
                final_label = "not_popup"
            else:
                if score >= args.min_score:
                    final_label = "popup"
                elif score >= 0.4:
                    final_label = "maybe"
                else:
                    final_label = "not_popup"

            # 5) (optional) future hook for LLM on "maybe"
            if args.use_llm and final_label == "maybe":
                # TODO: call router/llm_agent here later
                pass

            # 6) keep only things we actually want to hide
            if final_label != "not_popup":
                decisions.append(
                    {
                        "selector": cand.get("selector") or cand.get("best_selector"),
                        "action": "hide_css",
                        "confidence": score,
                        "label": final_label,
                        "lang": lang,
                    }
                )

        out_path = out_dir / host / (page_path.stem + ".decisions.json")
        write_json(
            str(out_path),
            {"host": host, "page": page.get("url"), "decisions": decisions},
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
