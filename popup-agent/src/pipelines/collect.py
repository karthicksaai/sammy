# src/pipelines/collect.py
import argparse, sys, pathlib
from pathlib import Path
from typing import List
from src.collector.runner import run_parallel  # thin wrapper over your collector
from src.utils.io import ensure_dir

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--urls-file", required=True)
    p.add_argument("--outdir", default="data/raw")
    p.add_argument("--db-path", default="data/sqlite/collector_manifest.sqlite3")
    p.add_argument("--profiles", default="desktop,mobile")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--timeout-ms", type=int, default=45000)
    return p.parse_args()

def read_urls(path: str) -> List[str]:
    txt = Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
    return [u.strip() for u in txt if u.strip() and not u.strip().startswith("#")]

def main():
    args = parse_args()
    ensure_dir(args.outdir)
    ensure_dir(Path(args.db_path).parent)
    urls = read_urls(args.urls_file)
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    run_parallel(urls=urls, outdir=args.outdir, db_path=args.db_path, profiles=profiles, workers=args.workers,timeout_ms=args.timeout_ms)

if __name__ == "__main__":
    sys.exit(main())
