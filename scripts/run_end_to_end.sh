#!/usr/bin/env bash
set -e
bash scripts/run_collect.sh
bash scripts/run_classify.sh
python -m src.pipelines.remediate --decisions-dir data/decisions --out-css data/decisions/combined.css
