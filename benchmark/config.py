"""
Configuration management — stores user settings in a YAML file.
"""

from pathlib import Path

import yaml

CONFIG_PATH = Path(__file__).parent.parent / "config.yaml"

FIELD_META = {
    "plug_ip": {"prompt": "Shelly Gen3 S plug IP address", "default": None},
    "wattseal_exe_path": {"prompt": "Path to WattSeal.exe", "default": None},
}


def load_config() -> dict:
    """Load the YAML config file, or return an empty dict if it doesn't exist."""
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, "r") as f:
            return yaml.safe_load(f) or {}
    return {}


def save_config(config: dict) -> None:
    """Persist the config dict to disk as YAML."""
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(config, f, default_flow_style=False)


def get_config(require: list[str]) -> dict:
    """
    Load config, interactively prompt for each key in *require* that is
    missing (or let the user override the cached value), save, and return
    the full config dict.
    """
    config = load_config()
    changed = False

    for key in require:
        meta = FIELD_META[key]
        cached = config.get(key) or meta["default"]
        display = cached or "(none)"
        user_input = input(f"{meta['prompt']} [{display}]: ").strip()
        value = user_input or cached
        if not value:
            raise SystemExit(f"Error: {meta['prompt']} is required.")
        if value != config.get(key):
            config[key] = value
            changed = True

    if changed:
        save_config(config)

    return config
