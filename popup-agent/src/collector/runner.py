# src/collector/runner.py
from typing import List
from pathlib import Path
from src.collector.collector import run_parallel_collect  # adapt from your collector.py

def run_parallel(urls: List[str], outdir: str, db_path: str, profiles: List[str], workers: int, timeout_ms=45000):
    Path(outdir).mkdir(parents=True, exist_ok=True)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    run_parallel_collect(urls=urls, outdir=outdir, db_path=db_path, profiles=profiles, workers=workers, timeout_ms=timeout_ms)
