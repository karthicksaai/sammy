#!/usr/bin/env bash
set -e
python -m src.pipelines.classify \
  --in-dir data/raw \
  --out-dir data/decisions \
  --min-score 0.6
