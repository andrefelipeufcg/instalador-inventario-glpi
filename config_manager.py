"""Parâmetros públicos escolhidos ao gerar a release."""
import json
import sys
from pathlib import Path

def public_config():
    if getattr(sys, "frozen", False):
        from release_settings import SETTINGS
        portal, msi, digest = SETTINGS
        return portal, Path(sys._MEIPASS) / "bats" / msi, digest
    root = Path(__file__).resolve().parent
    metadata = root / "build/public.json"
    config = json.loads(metadata.read_text(encoding="utf-8"))
    return config["portal"], root / "bats" / config["msi"], config["sha256"]

