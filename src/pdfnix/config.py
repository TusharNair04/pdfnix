"""Small, validated TOML preferences. Passwords and overwrite permission are per run."""

import json
import os
import tomllib
from pathlib import Path
from typing import Any

from .errors import PDFNixError
from .files import Options, stage_outputs

DEFAULTS = {
    "general": {"color": True, "progress": True},
    "rendering": {"dpi": 200, "format": "png", "jpeg_quality": 92},
    "images": {"dpi": 150},
    "split": {"every": 1},
}
Settings = dict[str, dict[str, Any]]


def config_path(explicit: Path | None) -> Path:
    if explicit is not None:
        return Path(explicit).expanduser().absolute()
    if name := os.getenv("PDFNIX_CONFIG"):
        return Path(name).expanduser().absolute()
    folder = os.getenv("XDG_CONFIG_HOME") or os.getenv("APPDATA")
    root = Path(folder).expanduser() if folder else Path.home() / ".config"
    return (root / "pdfnix" / "config.toml").absolute()


def preference_source(destination: Path, explicit: Path | None) -> Path:
    """Read previous preferences until the first PDFNix configuration is saved."""
    if explicit or os.getenv("PDFNIX_CONFIG") or destination.exists():
        return destination
    legacy = os.getenv("PDFX_LOCAL_CONFIG")
    previous = (
        Path(legacy).expanduser().absolute()
        if legacy
        else destination.parent.parent / "pdfx-local" / "config.toml"
    )
    return previous if previous.is_file() else destination


def validate(key: str, value: object) -> None:
    section, _, field = key.partition(".")
    if section not in DEFAULTS or field not in DEFAULTS[section]:
        raise PDFNixError(f"Unknown configuration key '{key}'. See config list.")
    if type(value) is not type(DEFAULTS[section][field]):
        raise PDFNixError(f"Wrong value type for '{key}'. See config list.")
    if isinstance(value, int):
        if field == "dpi" and not 36 <= value <= 1200:
            raise PDFNixError(f"{key} must be between 36 and 1200.")
        if field == "jpeg_quality" and not 1 <= value <= 100:
            raise PDFNixError(f"{key} must be between 1 and 100.")
        if field == "every" and value < 1:
            raise PDFNixError(f"{key} must be at least one.")
    if field == "format" and value not in ("png", "jpg", "jpeg"):
        raise PDFNixError("rendering.format must be png, jpg or jpeg.")


def load_defaults() -> Settings:
    return {name: dict(fields) for name, fields in DEFAULTS.items()}


def load(path: Path, *, required: bool = False) -> Settings:
    settings = load_defaults()
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except FileNotFoundError:
        if required:
            raise PDFNixError(f"Configuration file missing: {path}") from None
        return settings
    except (ValueError, UnicodeError) as exc:
        raise PDFNixError(f"Invalid TOML configuration in {path}: {exc}") from exc
    for name, group in data.items():
        if name not in DEFAULTS or not isinstance(group, dict):
            raise PDFNixError(f"Unknown or invalid configuration section '{name}'.")
        for field, value in group.items():
            validate(f"{name}.{field}", value)
            settings[name][field] = value
    return settings


def set_value(settings: Settings, key: str, raw: str) -> None:
    section, _, field = key.partition(".")
    if section not in settings or field not in settings[section]:
        raise PDFNixError(f"Unknown configuration key '{key}'. See config list.")
    value: object = raw.lower()
    if type(settings[section][field]) is not str:
        try:
            value = json.loads(raw.lower())
        except ValueError as exc:
            raise PDFNixError(f"Invalid value for '{key}'. See config list.") from exc
    validate(key, value)
    settings[section][field] = value


def render(settings: Settings) -> str:
    return (
        "\n\n".join(
            "\n".join([f"[{section}]", *(f"{k} = {json.dumps(v)}" for k, v in values.items())])
            for section, values in settings.items()
        )
        + "\n"
    )


def save(path: Path, settings: Settings, *, replace: bool, dry_run: bool) -> None:
    with stage_outputs([path], options=Options(force=replace, dry_run=dry_run)) as staged:
        if staged:
            staged[0].write_text(render(settings), encoding="utf-8")
