"""Generate Typer completions without requiring access to the process list."""

import os
import subprocess
from pathlib import Path
from typing import Any

import typer
from typer._completion_shared import get_completion_script, install

from .terminal import emit


def _shell() -> str:
    if override := os.getenv("PDFNIX_SHELL"):
        return override
    if shell := os.getenv("SHELL"):
        return Path(shell).name
    return "powershell" if os.name == "nt" else "bash"


def _powershell_profile(shell: str, script: str) -> Path:
    # Typer's PowerShell installer also changes the user's execution policy.
    # Only append our completion block and leave that policy alone.
    profile = subprocess.check_output(
        [shell, "-NoProfile", "-Command", "$PROFILE"], text=True
    ).strip()
    path = Path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or script not in path.read_text(encoding="utf-8-sig"):
        with path.open("a", encoding="utf-8") as file:
            file.write(f"\n{script}\n")
    return path


def handle_completion(ctx: Any, param: Any, value: Any) -> None:
    if not value or ctx.resilient_parsing:
        return
    shell = value if isinstance(value, str) else _shell()
    if shell not in ("bash", "zsh", "fish", "powershell", "pwsh"):
        raise typer.BadParameter("Set PDFNIX_SHELL to bash, zsh, fish, powershell or pwsh.")
    script = get_completion_script(prog_name="pdfnix", complete_var="_PDFNIX_COMPLETE", shell=shell)
    if param.name == "show_completion":
        result = script
    elif ctx.meta["preview"]:
        result = f"Would install completion for {shell}"
    else:
        try:
            if shell in ("powershell", "pwsh"):
                path = _powershell_profile(shell, script)
            else:
                _, path = install(shell=shell, prog_name="pdfnix")
        except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
            raise typer.BadParameter(f"Cannot install completion: {exc}") from exc
        result = f"Installed {shell} completion in {path}. Restart your shell."
    if ctx.meta["json_requested"]:
        emit({"ok": True, "shell": shell, "result": result})
    else:
        typer.echo(result)
    raise typer.Exit()
