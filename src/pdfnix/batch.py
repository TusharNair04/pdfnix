"""Sequential, deterministic directory jobs with shared file safety checks."""

from dataclasses import replace
from enum import StrEnum
from pathlib import Path
from typing import Any

import pikepdf

from . import compression, documents, editing, inspection
from .errors import PDFNixError
from .files import DEFAULT_OPTIONS, Options, stage_outputs


class Operation(StrEnum):
    INFO = "info"
    CHECK = "check"
    OPTIMIZE = "optimize"
    COMPRESS = "compress"
    TEXT = "to-text"
    REVERSE = "reverse"
    ROTATE = "rotate"


def _write(
    operation: Operation,
    source: Path,
    target: Path,
    options: Options,
    preset: str,
    pages: str,
    degrees: int,
) -> None:
    match operation:
        case Operation.OPTIMIZE:
            documents.optimize(source, target, options=options)
        case Operation.COMPRESS:
            compression.compress(source, target, preset=preset, options=options)
        case Operation.TEXT:
            inspection.to_text(source, target, pages=pages, options=options)
        case Operation.REVERSE:
            editing.reverse(source, target, options=options)
        case Operation.ROTATE:
            documents.rotate(source, pages, degrees, target, options=options)
        case _:
            raise PDFNixError("Unsupported batch writer.")


def run(
    operation: Operation,
    folder: Path,
    *,
    out_dir: Path | None = None,
    recursive: bool = False,
    preset: str = "balanced",
    pages: str = "all",
    degrees: int = 90,
    options: Options = DEFAULT_OPTIONS,
    skip_existing: bool = False,
) -> list[dict[str, Any]]:
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise PDFNixError(f"Expected a directory: {folder}")
    sources = inspection.pdf_files(folder, recursive)
    inner = replace(options, progress=None)
    records: list[dict[str, Any]] = []
    if operation in (Operation.INFO, Operation.CHECK):
        if out_dir or skip_existing:
            raise PDFNixError("Read-only batch operations do not write output files.")
        for i, path in enumerate(sources, 1):
            if operation == Operation.INFO:
                records.append(
                    {"file": str(path), "properties": documents.info(path, options.password)}
                )
            else:
                try:
                    report = inspection.check(path, options=inner)
                except (pikepdf.PdfError, pikepdf.PasswordError, OSError, PDFNixError) as exc:
                    # A directory check should report every unreadable input in one pass.
                    report = {
                        "file": str(path),
                        "valid": False,
                        "pages": None,
                        "issues": [str(exc)],
                    }
                records.append(report)
            options.advance(i, len(sources))
        return records

    if skip_existing and options.force:
        raise PDFNixError("Choose either --skip-existing or --force.")
    destination = (out_dir or Path(f"batch-{operation.value}")).expanduser().absolute()
    resolved = destination.resolve()
    if resolved != folder and resolved.is_relative_to(folder):
        sources = [path for path in sources if not path.is_relative_to(resolved)]
    if not sources:
        raise PDFNixError("No inputs remain outside the output directory.")
    suffix = ".txt" if operation == Operation.TEXT else ".pdf"
    outputs = [destination / (path.stem + suffix) for path in sources]
    if len({path.name.casefold() for path in outputs}) != len(outputs):
        raise PDFNixError("Duplicate output names across folders. Run these folders separately.")
    tasks = []
    for source, output in zip(sources, outputs, strict=True):
        skipped = skip_existing and output.is_file()
        records.append({"file": str(source), "output": str(output), "skipped": skipped})
        if not skipped:
            tasks.append((source, output))
    if not tasks:
        return records
    # Only the outer transaction publishes files. Individual writers prepare
    # their own results inside its private directory.
    with stage_outputs([output for _, output in tasks], inputs=sources, options=options) as staged:
        for i, (source, output) in enumerate(tasks):
            target = output if options.dry_run else staged[i]
            try:
                _write(operation, source, target, inner, preset, pages, degrees)
            except Exception as exc:
                raise PDFNixError(f"Batch failed for {source.name}: {exc}") from exc
            options.advance(i + 1, len(tasks))
    return records
