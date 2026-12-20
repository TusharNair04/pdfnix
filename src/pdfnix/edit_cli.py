"""Page manipulation and document marking commands."""

from pathlib import Path
from typing import Annotated

import typer

from .bindings import InputPdf, LocalCommand, Output, Pages, Password
from .terminal import Terminal

commands = typer.Typer()


@commands.command("insert", cls=LocalCommand, rich_help_panel="Page operations")
def insert(
    ctx: typer.Context,
    input_pdf: InputPdf,
    additional: InputPdf,
    after: Annotated[
        int | None, typer.Option("--after", min=0, help="Insert after page N. Zero prepends.")
    ] = None,
    before: Annotated[int | None, typer.Option("--before", min=1)] = None,
    pages: Pages = "all",
    output: Output = Path("inserted.pdf"),
    password: Password = None,
) -> None:
    """Insert pages from a second PDF. The default position is the end."""
    from .editing import splice

    ui: Terminal = ctx.obj
    splice(
        input_pdf,
        additional,
        output,
        after=after,
        before=before,
        source_pages=pages,
        options=ui.options(password),
    )
    ui.created(output)


@commands.command("replace", cls=LocalCommand, rich_help_panel="Page operations")
def replace(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages,
    replacement: Annotated[
        Path, typer.Option("--with", help="PDF to insert in place of the range.")
    ],
    source_pages: Annotated[str, typer.Option("--source-pages")] = "all",
    output: Output = Path("replaced.pdf"),
    password: Password = None,
) -> None:
    """Replace a contiguous range with pages from another PDF."""
    from .editing import splice

    ui: Terminal = ctx.obj
    splice(
        input_pdf,
        replacement,
        output,
        replace=pages,
        source_pages=source_pages,
        options=ui.options(password),
    )
    ui.created(output)


@commands.command("reverse", cls=LocalCommand, rich_help_panel="Page operations")
def reverse(
    ctx: typer.Context,
    input_pdf: InputPdf,
    output: Output = Path("reversed.pdf"),
    password: Password = None,
) -> None:
    """Reverse the entire page order."""
    from . import editing

    ui: Terminal = ctx.obj
    editing.reverse(input_pdf, output, options=ui.options(password))
    ui.created(output)


@commands.command("crop", cls=LocalCommand, rich_help_panel="Page operations")
def crop(
    ctx: typer.Context,
    input_pdf: InputPdf,
    margin: Annotated[
        str,
        typer.Option("--margin", help="One length or top,right,bottom,left in pt, mm, cm or in."),
    ],
    pages: Pages = "all",
    output: Output = Path("cropped.pdf"),
    password: Password = None,
) -> None:
    """Reduce visible margins. Cropped content remains in the PDF."""
    from . import editing

    ui: Terminal = ctx.obj
    editing.crop(input_pdf, output, margin, pages=pages, options=ui.options(password))
    ui.created(output)


@commands.command("resize", cls=LocalCommand, rich_help_panel="Page operations")
def resize(
    ctx: typer.Context,
    input_pdf: InputPdf,
    size: Annotated[
        str, typer.Option("--size", help="A3, A4, A5, Letter, Legal, Tabloid or 8inx10in.")
    ],
    pages: Pages = "all",
    fit: Annotated[
        bool, typer.Option("--fit/--stretch", help="Keep proportions or fill the sheet.")
    ] = True,
    landscape: Annotated[bool, typer.Option("--landscape")] = False,
    output: Output = Path("resized.pdf"),
    password: Password = None,
) -> None:
    """Fit selected pages to a paper size while keeping vector content."""
    from . import editing

    ui: Terminal = ctx.obj
    editing.resize(
        input_pdf,
        output,
        size,
        pages=pages,
        fit=fit,
        landscape=landscape,
        options=ui.options(password),
    )
    ui.created(output)


@commands.command("watermark", cls=LocalCommand, rich_help_panel="Marking")
def watermark(
    ctx: typer.Context,
    input_pdf: InputPdf,
    text: Annotated[str | None, typer.Option("--text", help="Single-line text.")] = None,
    image: Annotated[
        Path | None, typer.Option("--image", help="Logo or graphic. Transparency is honored.")
    ] = None,
    pages: Pages = "all",
    opacity: Annotated[float, typer.Option("--opacity", min=0.0, max=1.0)] = 0.25,
    angle: Annotated[float, typer.Option("--angle", help="Counterclockwise degrees.")] = 0,
    position: str = "center",
    font_size: float = 48,
    output: Output = Path("watermarked.pdf"),
    password: Password = None,
) -> None:
    """Overlay text or an image on selected pages."""
    from .marks import mark

    ui: Terminal = ctx.obj
    mark(
        input_pdf,
        output,
        pages=pages,
        text=text,
        image=image,
        angle=angle,
        position=position,
        opacity=opacity,
        font_size=font_size,
        options=ui.options(password),
    )
    ui.created(output)


@commands.command("number", cls=LocalCommand, rich_help_panel="Marking")
def number(
    ctx: typer.Context,
    input_pdf: InputPdf,
    pages: Pages = "all",
    position: Annotated[
        str, typer.Option("--position", help="For example top-left or bottom-center.")
    ] = "bottom-center",
    fmt: Annotated[str, typer.Option("--format", help="Use {page} and {total}.")] = "{page}",
    start: Annotated[
        int, typer.Option("--start", min=0, help="Number assigned to the first document page.")
    ] = 1,
    font_size: float = 12,
    output: Output = Path("numbered.pdf"),
    password: Password = None,
) -> None:
    """Add visible, searchable page numbers."""
    from .marks import mark

    ui: Terminal = ctx.obj
    mark(
        input_pdf,
        output,
        pages=pages,
        numbering=fmt,
        start=start,
        position=position,
        font_size=font_size,
        opacity=1,
        options=ui.options(password),
    )
    ui.created(output)
