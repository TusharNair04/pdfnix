"""CLI commands for text, search, metadata, document checks and comparison."""

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from .bindings import Dpi, InputPdf, LocalCommand, OutDir, Output, Pages, Password
from .errors import PDFNixError
from .terminal import Terminal

commands = typer.Typer()


@commands.command("to-text", cls=LocalCommand, rich_help_panel="Conversion")
def to_text(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages = "all",
    password: Password = None,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="UTF-8 file. Defaults to stdout.")
    ] = None,
) -> None:
    """Extract the existing text layer from selected pages."""
    from . import inspection

    ui: Terminal = ctx.obj
    options = ui.options(password)
    if output is not None:
        inspection.to_text(input_pdf, output, pages=pages, options=options)
        ui.created(output)
        return
    content = inspection.read_pages(input_pdf, pages, options)
    if ui.flags.json_output:
        ui.result(pages=[{"page": number, "text": text} for number, text in content])
    else:
        for i, (_, text) in enumerate(content):
            if i:
                typer.echo("\f")
            typer.echo(text)


@commands.command("search", cls=LocalCommand, rich_help_panel="Inspection")
def search(
    ctx: typer.Context,
    source: Annotated[Path, typer.Argument(help="PDF file or directory.")],
    query: Annotated[str, typer.Argument(help="Literal text.")],
    pages: Pages = "all",
    ignore_case: Annotated[bool, typer.Option("--ignore-case", "-i")] = False,
    recursive: Annotated[bool, typer.Option("--recursive", "-r")] = False,
    fmt: Annotated[
        str, typer.Option("--format", help="text or pages, for use with --pages.")
    ] = "text",
    password: Password = None,
) -> None:
    """Find matching pages in searchable PDFs."""
    from . import inspection

    ui: Terminal = ctx.obj
    files = inspection.pdf_files(source, recursive)
    if fmt not in ("text", "pages") or (fmt == "pages" and len(files) != 1):
        raise PDFNixError("Use --format text, or --format pages with one PDF.")
    hits = []
    for path in files:
        found = inspection.search(
            path, query, pages=pages, ignore_case=ignore_case, options=ui.options(password)
        )
        hits.extend({"file": str(path), **match} for match in found)
    numbers = [hit["page"] for hit in hits]
    if ui.flags.json_output:
        ui.result(matches=hits, pages=numbers if len(files) == 1 else None)
    elif fmt == "pages":
        typer.echo(",".join(map(str, numbers)))
    else:
        for hit in hits:
            typer.echo(f"{hit['file']}:{hit['page']}  {hit['excerpt']}")
        if not hits and not ui.flags.quiet:
            typer.echo("No matching text found.", err=True)


@commands.command("check", cls=LocalCommand, rich_help_panel="Inspection")
def check(ctx: typer.Context, input_pdf: InputPdf, password: Password = None) -> None:
    """Check PDF syntax and report structural warnings."""
    from . import inspection

    ui: Terminal = ctx.obj
    result = inspection.check(input_pdf, options=ui.options(password))
    if ui.flags.json_output:
        ui.result(ok=result["valid"], **result)
    elif result["valid"]:
        if not ui.flags.quiet:
            typer.echo(f"{input_pdf} passed the syntax check ({result['pages']} pages).")
    else:
        for issue in result["issues"]:
            typer.echo(issue, err=True)
    if not result["valid"]:
        raise typer.Exit(1)


@commands.command("compare", cls=LocalCommand, rich_help_panel="Inspection")
def compare(
    ctx: typer.Context,
    first: InputPdf,
    second: InputPdf,
    mode: Annotated[str, typer.Option("--mode", help="both, text or visual.")] = "both",
    dpi: Dpi = None,
    password: Password = None,
) -> None:
    """Compare text and rendered pixels at matching page numbers."""
    from . import inspection

    ui: Terminal = ctx.obj
    result = inspection.compare(
        first, second, mode=mode, dpi=dpi or 96, options=ui.options(password)
    )
    if ui.flags.json_output:
        ui.result(**result)
    elif result["equal"]:
        typer.echo("No differences detected.")
    else:
        for key in ("text_changes", "visual_changes", "added", "removed"):
            if result[key]:
                typer.echo(
                    f"{key.replace('_', ' ').capitalize()}: {', '.join(map(str, result[key]))}"
                )


class MetadataAction(StrEnum):
    SHOW = "show"
    SET = "set"
    CLEAR = "clear"


@commands.command("metadata", cls=LocalCommand, rich_help_panel="Inspection")
def metadata_command(
    ctx: typer.Context,
    action: MetadataAction,
    input_pdf: InputPdf,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    title: str | None = None,
    author: str | None = None,
    subject: str | None = None,
    keywords: str | None = None,
    creator: str | None = None,
    producer: str | None = None,
    password: Password = None,
) -> None:
    """Show, set or clear document-level metadata."""
    from . import metadata

    ui: Terminal = ctx.obj
    fields = {
        "title": title,
        "author": author,
        "subject": subject,
        "keywords": keywords,
        "creator": creator,
        "producer": producer,
    }
    updates = {key: value for key, value in fields.items() if value is not None}
    if action == MetadataAction.SHOW:
        if output is not None or updates:
            raise PDFNixError("Use metadata set to edit metadata.")
        values = metadata.show(input_pdf, options=ui.options(password))
        if ui.flags.json_output:
            ui.result(metadata=values)
        elif not values:
            typer.echo("No document metadata found.")
        else:
            for key, value in values.items():
                typer.echo(f"{key}: {value}")
        return
    clear = action == MetadataAction.CLEAR
    output = output or Path("cleared.pdf" if clear else "metadata.pdf")
    metadata.update(input_pdf, output, updates, clear=clear, options=ui.options(password))
    ui.created(output)


@commands.command("extract-images", cls=LocalCommand, rich_help_panel="Conversion")
def extract_images(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages = "all",
    out_dir: OutDir = Path("embedded-images"),
    password: Password = None,
) -> None:
    """Save embedded images at native resolution as PNG files."""
    from . import images

    ui: Terminal = ctx.obj
    outputs = images.extract_images(input_pdf, out_dir, pages=pages, options=ui.options(password))
    ui.created(*outputs)
    if not outputs and not ui.flags.quiet and not ui.flags.json_output:
        typer.echo("No embedded images found.", err=True)


@commands.command("compress", cls=LocalCommand, rich_help_panel="Optimization")
def compress(
    ctx: typer.Context,
    input_pdf: InputPdf,
    output: Output = Path("compressed.pdf"),
    preset: Annotated[
        str, typer.Option("--preset", help="lossless, print, balanced, email or maximum.")
    ] = "balanced",
    dpi: Dpi = None,
    quality: Annotated[int | None, typer.Option("--quality", min=1, max=100)] = None,
    target_size: Annotated[
        str | None, typer.Option("--target-size", help="Best effort, e.g. 2MB.")
    ] = None,
    grayscale: Annotated[
        bool, typer.Option("--grayscale", help="Convert eligible images to gray.")
    ] = False,
    password: Password = None,
) -> None:
    """Compress embedded images and streams. Lossy unless using --preset lossless."""
    from . import compression

    ui: Terminal = ctx.obj
    stats = compression.compress(
        input_pdf,
        output,
        preset=preset,
        dpi=dpi,
        quality=quality,
        target_size=target_size,
        grayscale=grayscale,
        options=ui.options(password),
    )
    ui.created(output, **stats)
    if not (ui.flags.json_output or ui.flags.quiet or ui.flags.dry_run):
        typer.echo(
            f"{stats['original_bytes']:,} → {stats['output_bytes']:,} bytes "
            f"({stats['reduction_percent']}% reduction, {stats['images_changed']} images changed)"
        )
        if stats["target_met"] is False:
            typer.echo("Requested size could not be reached. Kept the smallest result.", err=True)


@commands.command("batch", cls=LocalCommand, rich_help_panel="Automation")
def batch_command(
    ctx: typer.Context,
    operation: Annotated[
        str, typer.Argument(help="info, check, compress, optimize, to-text, rotate or reverse.")
    ],
    folder: Annotated[Path, typer.Argument(help="Directory of PDF inputs.")],
    out_dir: Annotated[Path | None, typer.Option("--out-dir", "-o")] = None,
    recursive: Annotated[bool, typer.Option("--recursive", "-r")] = False,
    skip_existing: Annotated[bool, typer.Option("--skip-existing")] = False,
    preset: Annotated[str, typer.Option("--preset", help="Compression preset.")] = "balanced",
    pages: Pages = "all",
    degrees: Annotated[int, typer.Option("--degrees", help="For rotate.")] = 90,
    password: Password = None,
) -> None:
    """Process a directory of PDFs in deterministic filename order."""
    from . import batch

    ui: Terminal = ctx.obj
    try:
        job = batch.Operation(operation)
    except ValueError as exc:
        raise PDFNixError(f"Unknown operation '{operation}'. See batch --help.") from exc
    if (
        pages != "all"
        and job not in (batch.Operation.TEXT, batch.Operation.ROTATE)
        or preset != "balanced"
        and job != batch.Operation.COMPRESS
        or degrees != 90
        and job != batch.Operation.ROTATE
    ):
        raise PDFNixError("The chosen option does not apply to this batch operation.")
    records = batch.run(
        job,
        folder,
        out_dir=out_dir,
        recursive=recursive,
        preset=preset,
        pages=pages,
        degrees=degrees,
        options=ui.options(password),
        skip_existing=skip_existing,
    )
    ok = all(item.get("valid", True) for item in records)
    outputs = [Path(row["output"]) for row in records if "output" in row and not row["skipped"]]
    if ui.flags.json_output:
        ui.result(ok=ok, operation=operation, results=records, outputs=list(map(str, outputs)))
    elif job == batch.Operation.INFO:
        for item in records:
            props = item["properties"]
            typer.echo(
                f"{item['file']}  {props['Pages']} pages  PDF {props['PDF version']}  "
                f"encrypted={props['Encrypted']}"
            )
    elif job == batch.Operation.CHECK:
        for item in records:
            typer.echo(f"{item['file']}  {'OK' if item['valid'] else ', '.join(item['issues'])}")
    else:
        ui.created(*outputs)
        if not ui.flags.quiet and len(records) > len(outputs):
            typer.echo(f"Skipped {len(records) - len(outputs)} existing files.", err=True)
    if not ok:
        raise typer.Exit(1)
