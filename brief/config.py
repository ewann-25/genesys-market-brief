"""Loads config.yaml (non-secret settings) and environment secrets."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
HOLIDAYS_PATH = ROOT / "holidays.json"
TIPS_PATH = ROOT / "tips.json"
STATE_PATH = ROOT / "state" / "tips_state.json"
FONTS_DIR = ROOT / "assets" / "fonts"
OUTPUT_DIR = ROOT / "output"

# Values that mean "you haven't filled this in yet".
PLACEHOLDER_MARKERS = ("XXX", "example.com")


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@dataclass
class Secrets:
    """Read from environment variables (GitHub Secrets in Actions, or a local .env)."""

    gmail_address: str = ""
    gmail_app_password: str = ""
    dad_email: str = ""
    my_email: str = ""

    @classmethod
    def from_env(cls) -> "Secrets":
        _load_dotenv(ROOT / ".env")
        return cls(
            gmail_address=os.environ.get("GMAIL_ADDRESS", "").strip(),
            # Gmail shows app passwords with spaces ("abcd efgh ..."); spaces are not part of it.
            gmail_app_password=os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip(),
            dad_email=os.environ.get("DAD_EMAIL", "").strip(),
            my_email=os.environ.get("MY_EMAIL", "").strip(),
        )

    def missing(self, *names: str) -> list[str]:
        return [n for n in names if not getattr(self, n.lower())]


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader for local runs (KEY=value lines). Never overrides real env vars."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def placeholder_fields(cfg: dict[str, Any]) -> list[str]:
    """Footer fields that still contain placeholder text."""
    firm = cfg.get("firm", {})
    return [k for k in ("phone", "website") if any(m in str(firm.get(k, "")) for m in PLACEHOLDER_MARKERS)]
