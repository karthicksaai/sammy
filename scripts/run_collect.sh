#!/usr/bin/env bash
set -e
python -m src.pipelines.collect \
  --urls-file urls/urls2-1.txt \
  --outdir data/raw \
  --db-path data/sqlite/collector_manifest.sqlite3 \
  --profiles desktop,mobile \
  --workers 4
