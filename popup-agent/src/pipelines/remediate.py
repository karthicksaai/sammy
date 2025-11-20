# src/pipelines/remediate.py
import argparse, sys
from pathlib import Path
from src.utils.io import read_json

CSS_TEMPLATE = """
/* auto-generated hide rules */
{rules}
"""

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--decisions-dir", default="data/decisions")
    p.add_argument("--out-css", default="data/decisions/combined.css")
    return p.parse_args()

def main():
    args = parse_args()
    rules = []
    for host_dir in Path(args.decisions_dir).glob("*"):
        if host_dir.is_dir():
            for f in host_dir.glob("*.decisions.json"):
                d = read_json(str(f))
                for dec in d.get("decisions", []):
                    if dec.get("action") == "hide_css" and dec.get("selector"):
                        rules.append(f"{dec['selector']} {{ display: none !important; }}")
    Path(args.out_css).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_css).write_text(CSS_TEMPLATE.format(rules="\n".join(rules)), encoding="utf-8")
    return 0

if __name__ == "__main__":
    sys.exit(main())
# src/pipelines/remediate.py
import argparse, sys
from pathlib import Path
from src.utils.io import read_json

CSS_TEMPLATE = """
/* auto-generated hide rules */
{rules}
"""

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--decisions-dir", default="data/decisions")
    p.add_argument("--out-css", default="data/decisions/combined.css")
    return p.parse_args()

def main():
    args = parse_args()
    rules = []
    for host_dir in Path(args.decisions_dir).glob("*"):
        if host_dir.is_dir():
            for f in host_dir.glob("*.decisions.json"):
                d = read_json(str(f))
                for dec in d.get("decisions", []):
                    if dec.get("action") == "hide_css" and dec.get("selector"):
                        rules.append(f"{dec['selector']} {{ display: none !important; }}")
    Path(args.out_css).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_css).write_text(CSS_TEMPLATE.format(rules="\n".join(rules)), encoding="utf-8")
    return 0

if __name__ == "__main__":
    sys.exit(main())
