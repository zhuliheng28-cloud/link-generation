"""Lightweight .env loader using Python stdlib only."""

from __future__ import annotations

import os
from typing import Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_local_env(env_path: Optional[str] = None) -> None:
    """Populate os.environ from a local .env file without overriding existing environment variables."""
    target = env_path or os.path.join(BASE_DIR, ".env")
    if not os.path.isfile(target):
        return
    try:
        with open(target, "r", encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip()
                if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
                    val = val[1:-1]
                if key:
                    os.environ.setdefault(key, val)
    except OSError:
        pass
