# src/pipelines/classify.py
import argparse, sys
from pathlib import Path
from src.utils.io import read_json, write_json
from src.collector.heuristics import heuristic_label
from src.automation.filters import ignore_candidate

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--in-dir", default="data/raw")
    p.add_argument("--out-dir", default="data/decisions")
    p.add_argument("--min-score", type=float, default=0.6)
    p.add_argument("--use-llm", action="store_true",  help="send 'maybe' to LLM")
    return p.parse_args()

def iter_candidate_files(in_dir: Path):
    for host_dir in in_dir.glob("*"):
        if host_dir.is_dir():
            for page_json in host_dir.glob("*.json"):
                yield host_dir.name, page_json

def main():
    args = parse_args()
    in_dir = Path(args.in_dir); out_dir = Path(args.out_dir)
    for host, page_path in iter_candidate_files(in_dir):
        page = read_json(str(page_path))
        decisions = []
        for cand in page.get("candidates", []):
            if ignore_candidate(cand):
                continue
            result = heuristic_label(cand)
            if args.use_llm and result["label"] == "maybe":
                # integrate LLM here later (router -> llm_agent)
                pass
            if result["label"] != "not_popup":
                decisions.append({
                    "selector": cand.get("best_selector"),
                    "action": "hide_css",
                    "confidence": result["score"],
                    "label": result["label"],
                })
        out_path = out_dir / host / (page_path.stem + ".decisions.json")
        write_json(str(out_path), {"host": host, "page": page.get("url"), "decisions": decisions})
    return 0

if __name__ == "__main__":
    sys.exit(main())
