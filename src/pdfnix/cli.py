"""Typer bindings for PDFNix."""

import os
import sys
from copy import copy
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.table import Table
from rich.text import Text
from typer.core import TyperGroup, TyperOption

from . import MOTTO, __version__, config, edit_cli, inspect_cli
from .bindings import Dpi, InputPdf, LocalCommand, OutDir, Output, Pages, Password, Template
from .completion import handle_completion
from .diagnostics import diagnose
from .errors import PDFNixError
from .terminal import Terminal, emit


def _forward(ctx: Any, param: Any, value: Any) -> None:
    if value:
        ctx.find_root().params[param.name] = value


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


class GlobalGroup(TyperGroup):
    """Let Typer parse shared flags on either side of the command name."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        for command in self.commands.values():
            for param in self.params:
                if not isinstance(param, TyperOption) or param.name == "version":
                    continue
                option = copy(param)
                option.expose_value = False
                option.callback = _forward
                option.hidden = True
                command.params.append(option)

    def main(self, *args: Any, **kwargs: Any) -> Any:
        # Typer creates its own Rich consoles for help and usage errors.
        argv = kwargs.get("args", args[0] if args else None)
        if argv is None:
            argv = sys.argv[1:]
        if "--no-color" not in argv and "NO_COLOR" not in os.environ:
            return super().main(*args, **kwargs)
        from typer import rich_utils

        previous = rich_utils.COLOR_SYSTEM
        try:
            rich_utils.COLOR_SYSTEM = None
            return super().main(*args, **kwargs)
        finally:
            rich_utils.COLOR_SYSTEM = previous

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        if not args and not ctx.resilient_parsing:
            args = ["tui"] if _interactive() else ["--help"]
        tokens = args[: args.index("--")] if "--" in args else args
        ctx.meta["json_requested"] = "--json" in tokens
        ctx.meta["preview"] = "--dry-run" in tokens
        for param in self.params:
            if param.name in ("show_completion", "install_completion"):
                param.callback = handle_completion
        try:
            return super().parse_args(ctx, args)
        except typer.TyperException as exc:
            self._usage_error(ctx, exc)
            raise

    def invoke(self, ctx: Any) -> Any:
        try:
            return super().invoke(ctx)
        except typer.TyperException as exc:
            self._usage_error(ctx, exc)
            raise

    @staticmethod
    def _usage_error(ctx: Any, exc: typer.TyperException) -> None:
        if ctx.meta.get("json_requested"):
            emit({"ok": False, "error": exc.format_message()}, error=True)
            raise typer.Exit(exc.exit_code) from exc


app = typer.Typer(
    name="pdfnix",
    cls=GlobalGroup,
    subcommand_metavar="[COMMAND [ARGS]...]",
    add_completion=True,
    context_settings={"help_option_names": ["-h", "--help"]},
    pretty_exceptions_show_locals=False,
    help=(
        f"PDFNix · {MOTTO}\n\n"
        "Run pdfnix with no arguments in a terminal to open the interactive menu."
    ),
    epilog="Run pdfnix demo to create a sample PDF.",
)


def _version(ctx: typer.Context, value: bool) -> None:
    if value and not ctx.resilient_parsing:
        if ctx.meta.get("json_requested"):
            emit({"ok": True, "version": __version__})
        else:
            typer.echo(f"PDFNix {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            is_eager=True,
            callback=_version,
            expose_value=False,
            help="Show the installed version.",
        ),
    ] = False,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit machine-readable JSON.")
    ] = False,
    quiet: Annotated[
        bool, typer.Option("--quiet", "-q", help="Hide progress and creation messages.")
    ] = False,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Report settings and duration on stderr.")
    ] = False,
    no_color: Annotated[bool, typer.Option("--no-color", help="Disable colored output.")] = False,
    no_progress: Annotated[
        bool, typer.Option("--no-progress", help="Disable progress bars.")
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", help="Include diagnostic tracebacks on failure.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Validate and preview without writing.")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Replace existing outputs, protecting inputs.")
    ] = False,
    ask_password: Annotated[
        bool, typer.Option("--ask-password", help="Prompt privately for the input PDF password.")
    ] = False,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Read preferences from a TOML file.")
    ] = None,
) -> None:
    """Shared options may appear before or after a subcommand."""


def command(name: str, panel: str) -> Any:
    return app.command(name, cls=LocalCommand, rich_help_panel=panel)


@command("demo", "Setup")
def demo(ctx: typer.Context, output: Output = Path("pdfnix-demo.pdf")) -> None:
    """Create a searchable four-page sample PDF with an embedded image."""
    from .demo import create_sample

    ui: Terminal = ctx.obj
    create_sample(output, options=ui.options())
    ui.created(output)


@command("info", "Inspection")
def info(ctx: typer.Context, input_pdf: InputPdf, password: Password = None) -> None:
    """Show page count, PDF version, encryption state and metadata."""
    from . import documents

    ui: Terminal = ctx.obj
    properties = documents.info(input_pdf, password)
    if ui.flags.json_output:
        ui.result(
            file=str(input_pdf),
            size_bytes=input_pdf.expanduser().stat().st_size,
            pages=int(properties.pop("Pages")),
            pdf_version=properties.pop("PDF version"),
            encrypted=properties.pop("Encrypted") == "yes",
            metadata=properties,
        )
        return
    table = Table("Property", "Value", title=Text(input_pdf.name))
    for key, value in properties.items():
        table.add_row(key, Text(value))
    ui.console.print(table)


@command("to-images", "Conversion")
def to_images(
    ctx: typer.Context,
    input_pdf: InputPdf,
    out_dir: OutDir = Path("pages"),
    pages: Pages = "all",
    dpi: Dpi = None,
    fmt: Annotated[str | None, typer.Option("--format", "-f", help="png, jpg or jpeg.")] = None,
    quality: Annotated[
        int | None, typer.Option("--quality", min=1, max=100, help="JPEG quality.")
    ] = None,
    output_template: Template = None,
    password: Password = None,
) -> None:
    """Render selected PDF pages to PNG or JPEG."""
    from . import images

    ui: Terminal = ctx.obj
    defaults = ui.settings["rendering"]
    ui.created(
        *images.to_images(
            input_pdf,
            out_dir,
            pages,
            dpi or defaults["dpi"],
            fmt if fmt is not None else defaults["format"],
            quality or defaults["jpeg_quality"],
            template=output_template,
            options=ui.options(password),
        )
    )


@command("images-to-pdf", "Conversion")
def images_to_pdf(
    ctx: typer.Context,
    inputs: Annotated[
        list[Path], typer.Argument(metavar="IMAGES...", help="Images in page order.")
    ],
    output: Output = Path("images.pdf"),
    dpi: Dpi = None,
) -> None:
    """Combine PNG, JPEG, WebP or TIFF images into a PDF."""
    from . import images

    ui: Terminal = ctx.obj
    images.images_to_pdf(inputs, output, dpi or ui.settings["images"]["dpi"], options=ui.options())
    ui.created(output)


@command("merge", "Page operations")
def merge(
    ctx: typer.Context,
    inputs: Annotated[list[Path], typer.Argument(help="PDF files in merge order.")],
    output: Output = Path("merged.pdf"),
    password: Password = None,
) -> None:
    """Merge multiple PDFs in the order supplied."""
    from . import documents

    ui: Terminal = ctx.obj
    documents.merge(inputs, output, options=ui.options(password))
    ui.created(output)


@command("remove", "Page operations")
def remove_pages(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages,
    output: Output = Path("output.pdf"),
    password: Password = None,
) -> None:
    """Remove selected pages. Use a dedicated tool for redaction."""
    from . import documents

    ui: Terminal = ctx.obj
    documents.remove_pages(input_pdf, pages, output, options=ui.options(password))
    ui.created(output)


@command("extract", "Page operations")
def extract_pages(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Annotated[
        str | None, typer.Option("--pages", help="Pages to copy, including duplicates.")
    ] = None,
    contains: Annotated[
        str | None, typer.Option("--contains", help="Copy pages containing literal text.")
    ] = None,
    ignore_case: Annotated[bool, typer.Option("--ignore-case", "-i")] = False,
    output: Output = Path("extracted.pdf"),
    password: Password = None,
) -> None:
    """Copy a page selection or pages containing a search phrase."""
    from . import documents

    ui: Terminal = ctx.obj
    if contains is not None:
        from .inspection import search

        matches = search(
            input_pdf,
            contains,
            pages=pages if pages is not None else "all",
            ignore_case=ignore_case,
            options=ui.options(password),
        )
        if not matches:
            raise PDFNixError("No matching pages found.")
        pages = ",".join(str(item["page"]) for item in matches)
    elif pages is None or ignore_case:
        raise PDFNixError("Choose --pages or --contains. Use --ignore-case with --contains.")
    documents.copy_pages(input_pdf, pages, output, options=ui.options(password))
    ui.created(output)


@command("split", "Page operations")
def split(
    ctx: typer.Context,
    input_pdf: InputPdf,
    out_dir: OutDir = Path("split"),
    every: Annotated[
        int | None, typer.Option("--every", min=1, help="Pages per output PDF.")
    ] = None,
    output_template: Template = None,
    password: Password = None,
) -> None:
    """Split a PDF into chunks (one page per file by default)."""
    from . import documents

    ui: Terminal = ctx.obj
    ui.created(
        *documents.split(
            input_pdf,
            out_dir,
            every or ui.settings["split"]["every"],
            template=output_template,
            options=ui.options(password),
        )
    )


@command("rotate", "Page operations")
def rotate(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages = "all",
    degrees: Annotated[int, typer.Option("--degrees", help="90, 180 or 270 clockwise.")] = 90,
    output: Output = Path("rotated.pdf"),
    password: Password = None,
) -> None:
    """Rotate selected pages clockwise."""
    from . import documents

    ui: Terminal = ctx.obj
    documents.rotate(input_pdf, pages, degrees, output, options=ui.options(password))
    ui.created(output)


@command("reorder", "Page operations")
def reorder(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages,
    output: Output = Path("reordered.pdf"),
    password: Password = None,
) -> None:
    """Rearrange pages in the specified order, including duplicates."""
    from . import documents

    ui: Terminal = ctx.obj
    documents.copy_pages(input_pdf, pages, output, options=ui.options(password))
    ui.created(output)


@command("optimize", "Optimization")
def optimize(
    ctx: typer.Context,
    input_pdf: InputPdf,
    output: Output = Path("optimized.pdf"),
    linearize: Annotated[
        bool, typer.Option("--linearize", help="Enable progressive loading.")
    ] = False,
    password: Password = None,
) -> None:
    """Optimize object and stream storage without downsampling images."""
    from . import documents

    ui: Terminal = ctx.obj
    documents.optimize(input_pdf, output, linearize=linearize, options=ui.options(password))
    ui.created(output)


def _password(ui: Terminal, supplied: str | None, label: str) -> str:
    if supplied is not None:
        return supplied
    if ui.flags.json_output:
        raise PDFNixError("Supply --password for non-interactive JSON operation.")
    return typer.prompt(label, hide_input=True, err=True)


@command("decrypt", "Passwords")
def decrypt(
    ctx: typer.Context,
    input_pdf: InputPdf,
    password: Password = None,
    output: Output = Path("decrypted.pdf"),
) -> None:
    """Remove PDF encryption when you know the password."""
    from . import documents

    ui: Terminal = ctx.obj
    documents.decrypt(input_pdf, _password(ui, password, "Password"), output, options=ui.options())
    ui.created(output)


@command("encrypt", "Passwords")
def encrypt(
    ctx: typer.Context,
    input_pdf: InputPdf,
    user_password: Annotated[
        str | None, typer.Option("--password", "-p", help="New password.")
    ] = None,
    owner_password: Annotated[
        str | None, typer.Option("--owner-password", help="Owner password.")
    ] = None,
    input_password: Annotated[
        str | None, typer.Option("--input-password", help="Current password.")
    ] = None,
    output: Output = Path("encrypted.pdf"),
) -> None:
    """Encrypt a PDF using AES encryption."""
    from . import documents

    ui: Terminal = ctx.obj
    new_password = "" if ui.flags.dry_run else _password(ui, user_password, "New password")
    documents.encrypt(
        input_pdf, new_password, owner_password, output, options=ui.options(input_password)
    )
    ui.created(output)


@command("doctor", "Setup")
def doctor(ctx: typer.Context) -> None:
    """Check core libraries and locate optional programs offline."""
    ui: Terminal = ctx.obj
    report = diagnose()
    ok = all(report["required"].values())
    if ui.flags.json_output:
        ui.result(ok=ok, version=__version__, config=str(ui.config_path), **report)
    else:
        table = Table("Component", "Version or path", title=f"PDFNix {__version__}")
        table.add_row("Python", f"{report['python']} ({report['platform']})")
        for name, value in report["required"].items():
            table.add_row(name, value or "Missing or unavailable")
        table.add_section()
        for name, value in report["optional"].items():
            table.add_row(f"{name} (optional)", Text(value or "Unavailable"))
        table.add_row("Configuration", Text(str(ui.config_path)))
        ui.console.print(table)
    if not ok:
        raise typer.Exit(1)


class Action(StrEnum):
    LIST = "list"
    INIT = "init"
    SET = "set"
    RESET = "reset"
    PATH = "path"


@command("config", "Setup")
def preferences(
    ctx: typer.Context,
    action: Annotated[Action, typer.Argument()] = Action.LIST,
    key: Annotated[str | None, typer.Argument()] = None,
    value: Annotated[str | None, typer.Argument()] = None,
) -> None:
    """Show or manage TOML preferences. Try config set rendering.dpi 300."""
    ui: Terminal = ctx.obj
    path = ui.config_path
    if action != Action.SET and (key is not None or value is not None):
        raise PDFNixError("Only config set accepts a key and value.")
    if action == Action.PATH:
        if ui.flags.json_output:
            ui.result(path=str(path))
        else:
            typer.echo(str(path))
        return
    settings = config.load(path)
    if action == Action.SET:
        if not key or value is None:
            raise PDFNixError("Use config set KEY VALUE.")
        config.set_value(settings, key, value)
    if action == Action.RESET:
        settings = config.load_defaults()
    if action != Action.LIST:
        config.save(path, settings, replace=action != Action.INIT, dry_run=ui.flags.dry_run)
    if ui.flags.json_output:
        ui.result(path=str(path), source=str(path), action=action.value, settings=settings)
    elif action == Action.LIST:
        typer.echo(f"{path}\n{config.render(settings)}", nl=False)
    elif not ui.flags.quiet:
        typer.echo(f"{'Would write' if ui.flags.dry_run else 'Saved'} {path}")


@command("tui", "Interactive")
def tui(
    ctx: typer.Context,
    path: Annotated[Path | None, typer.Argument(help="Starting PDF, image or folder.")] = None,
) -> None:
    """Open the interactive terminal interface. Type to filter tools, then press Enter."""
    ui: Terminal = ctx.obj
    if ui.flags.json_output or not _interactive():
        raise PDFNixError("The TUI needs an interactive terminal without --json.")
    if path is not None:
        path = path.expanduser().absolute()
        if not (path.is_file() or path.is_dir()):
            raise PDFNixError(f"File or directory not found: {path}")
    from .tui import launch

    launch(app, ui, path)


app.add_typer(edit_cli.commands)
app.add_typer(inspect_cli.commands)

if __name__ == "__main__":
    app()
