"""Настройки общие для сервера, CLI поиска и эксперимента."""
import os
from pathlib import Path

import yaml

SETTINGS = yaml.safe_load(Path(__file__).with_name("settings.yaml").read_text())
PRESET = os.getenv("NIMBUS_CONFIG", "candidate")
if PRESET not in SETTINGS["presets"]:
    raise ValueError("Для NIMBUS_CONFIG выберите baseline или candidate.")
RERANK = SETTINGS["presets"][PRESET]["rerank"]
PROMPT = SETTINGS["system"]
