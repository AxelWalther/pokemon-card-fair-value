"""Load config/settings.yaml."""

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load() -> dict:
    cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    # CARD_DATA is set by the demo, so that invented and collected data never mix
    cfg["data_dir"] = ROOT / os.environ.get("CARD_DATA", cfg["data_dir"])
    cfg["demo"] = (cfg["data_dir"] / "DEMO.txt").exists()
    return cfg


def secret(name: str) -> str:
    """Read a key from the environment (GitHub Secrets) or from the private .env file."""
    value = os.environ.get(name, "")
    env_file = ROOT / ".env"
    if not value and env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            key, _, text = line.partition("=")
            if key.strip() == name:
                value = text.strip().strip("\"'")
    if not value:
        raise RuntimeError(f"{name} is empty. Paste the key into {env_file}")
    return value
