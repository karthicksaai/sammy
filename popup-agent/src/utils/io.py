# src/utils/io.py
from pathlib import Path
import orjson

def ensure_dir(p):
    Path(p).mkdir(parents=True, exist_ok=True)

def read_json(path: str):
    return orjson.loads(Path(path).read_bytes())

def write_json(path: str, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(orjson.dumps(obj, option=orjson.OPT_INDENT_2))
