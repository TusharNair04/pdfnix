"""Offline dependency checks. Optional programs are discovered without running them."""

import platform
import shutil
from importlib import import_module, metadata
from typing import Any


def diagnose() -> dict[str, Any]:
    required: dict[str, str | None] = {}
    for package, module in (
        ("typer", "typer"),
        ("rich", "rich"),
        ("prompt-toolkit", "prompt_toolkit"),
        ("pikepdf", "pikepdf"),
        ("Pillow", "PIL.Image"),
        ("pypdfium2", "pypdfium2"),
    ):
        try:
            import_module(module)
            required[package] = metadata.version(package)
        except (ImportError, OSError):
            required[package] = None
    optional = {name: shutil.which(name) for name in ("tesseract", "ocrmypdf", "soffice")}
    return {
        "python": platform.python_version(),
        "platform": platform.system(),
        "required": required,
        "optional": optional,
    }
