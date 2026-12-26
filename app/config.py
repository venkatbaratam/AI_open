"""Read simple KEY=value settings without modifying the process environment."""

import os
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


def setting(name: str, default: str = "") -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    if ENV_PATH.is_file():
        for line in ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("'").strip('"') or default
    return default
