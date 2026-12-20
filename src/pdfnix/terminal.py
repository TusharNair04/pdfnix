"""One invocation's output policy, progress and diagnostics."""

import json
import os
import sys
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

import typer
from rich.console import Console
from rich.progress import Progress, TaskID

from . import config
from .errors import PDFNixError
from .files import Options


@dataclass
class Flags:
    json_output: bool = False
    quiet: bool = False
    verbose: bool = False
    no_color: bool = False
    no_progress: bool = False
    debug: bool = False
    dry_run: bool = False
    force: bool = False
    ask_password: bool = False
    config_file: Path | None = None


def emit(data: dict[str, Any], *, error: bool = False) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False), err=error)


def _message(exc: Exception) -> str:
    if isinstance(exc, ImportError):
        return "A dependency could not be loaded. Run pdfnix doctor."
    if isinstance(exc, (PDFNixError, OSError)):
        return str(exc)

    try:
        import pikepdf
        import pypdfium2 as pdfium
    except (ImportError, OSError):
        return str(exc)

    if isinstance(exc, pikepdf.PasswordError) or (
        isinstance(exc, pdfium.PdfiumError) and "password" in str(exc).lower()
    ):
        return "PDF password required or incorrect. Check the input password."
    if isinstance(exc, (pikepdf.PdfError, pikepdf.OutlineStructureError, pdfium.PdfiumError)):
        return f"Could not process PDF: {exc}"
    return str(exc)


class Terminal:
    def __init__(
        self,
        name: str,
        flags: Flags,
        *,
        report: Callable[[dict[str, Any]], None] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ):
        self.name = name
        self.flags = flags
        self.report = report
        self.progress = progress
        self.config_path: Path
        self.config_source: Path
        self.settings: config.Settings = {}
        self.console = Console()
        self.errors = Console(stderr=True)
        self.bar: Progress | None = None
        self.task: TaskID | None = None

    def _advance(self, completed: int, total: int) -> None:
        if self.bar is None:
            return
        if self.task is None:
            self.task = self.bar.add_task(self.name, total=total)
            self.bar.start()
        self.bar.update(self.task, total=total, completed=completed, refresh=completed == total)

    def options(self, password: str | None = None) -> Options:
        return Options(
            force=self.flags.force,
            dry_run=self.flags.dry_run,
            password=password,
            progress=self._advance if self.bar else self.progress,
        )

    def result(self, *, ok: bool = True, **data: Any) -> None:
        record = {"ok": ok, "command": self.name, "dry_run": self.flags.dry_run, **data}
        if self.report:
            self.report(record)
        else:
            emit(record)

    def created(self, *outputs: Path, **details: Any) -> None:
        self._stop_progress()
        paths = [str(path.expanduser().absolute()) for path in outputs]
        if self.flags.json_output:
            self.result(outputs=paths, **details)
        elif not self.flags.quiet:
            for path in paths:
                if self.flags.dry_run and Path(path).exists():
                    label = "Would replace:"
                else:
                    label = "Would create:" if self.flags.dry_run else "Created:"
                self.console.print(label, path, style="green", markup=False, soft_wrap=True)

    def _stop_progress(self) -> None:
        if self.bar and self.task is not None:
            self.bar.stop()
            self.task = None

    def _start(self) -> None:
        flags = self.flags
        self.config_path = config.config_path(flags.config_file)
        self.config_source = config.preference_source(self.config_path, flags.config_file)
        if flags.quiet and flags.verbose:
            raise PDFNixError("Choose either --quiet or --verbose.")
        if self.name not in ("config", "doctor"):
            explicit = bool(flags.config_file or os.getenv("PDFNIX_CONFIG"))
            self.settings = config.load(self.config_source, required=explicit)
        general = self.settings.get("general", {})
        if flags.no_color or "NO_COLOR" in os.environ or not general.get("color", True):
            self.console = Console(color_system=None)
            self.errors = Console(stderr=True, color_system=None)
        if (
            self.errors.is_terminal
            and general.get("progress", True)
            and not (flags.no_progress or flags.json_output or flags.quiet or flags.dry_run)
        ):
            self.bar = Progress(
                console=self.errors, transient=True, redirect_stdout=False, redirect_stderr=False
            )
        if (flags.verbose or flags.debug) and not flags.json_output:
            self.errors.print(
                f"Running {self.name} with configuration {self.config_source}",
                markup=False,
                soft_wrap=True,
            )

    @contextmanager
    def run(self) -> Iterator[None]:
        start = perf_counter()
        try:
            self._start()
            try:
                yield
            finally:
                self._stop_progress()
        except (typer.Exit, typer.Abort, typer.TyperException):
            raise
        except Exception as exc:
            message = _message(exc)
            if self.report:
                self.result(ok=False, error=message)
            elif self.flags.json_output:
                emit({"ok": False, "command": self.name, "error": message}, error=True)
            else:
                self.errors.print("Error:", message, style="red", markup=False, soft_wrap=True)
                if self.flags.debug:
                    traceback.print_exc(file=sys.stderr)
            raise typer.Exit(1) from exc
        if (self.flags.verbose or self.flags.debug) and not self.flags.json_output:
            self.errors.print(f"Finished {self.name} in {perf_counter() - start:.3f}s")
