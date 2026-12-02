"""Tester settings from environment variables (TESTER_*)."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = Path(os.environ.get("TESTER_DATA_DIR", ROOT / "data"))
# Where Agent Studio runs (pre-filled in the UI).
DEFAULT_TARGET = os.environ.get("TESTER_TARGET", "http://localhost:8000")
# How Agent Studio reaches this tester for webhooks (callback scenarios).
DEFAULT_CALLBACK = os.environ.get("TESTER_CALLBACK_URL", "http://localhost:8100")
# A preset API key (otherwise entered in the UI).
PRESET_TOKEN = os.environ.get("TESTER_TOKEN", "")


def data_dir() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR
