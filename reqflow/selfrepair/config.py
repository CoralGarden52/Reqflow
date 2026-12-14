"""Explicit opt-in from the existing YAML settings; no secret environment file."""
import json
from pathlib import Path

from .models import RepairPolicy


def load_policy(path):
    return RepairPolicy.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def configured_policy():
    from reqflow.config.profiles import get_setting

    setting = get_setting("self_repair", {})
    if not isinstance(setting, dict) or not setting.get("enabled", False):
        return None
    return load_policy(setting["policy_file"])
