"""Typer options and invocation policy shared across command groups."""

from pathlib import Path
from typing import Annotated, Any

import typer
from typer.core import TyperCommand

from .errors import PDFNixError
from .terminal import Flags, Terminal


class LocalCommand(TyperCommand):
    def invoke(self, ctx: Any) -> Any:
        ui = ctx.obj
        if not isinstance(ui, Terminal):
            ui = Terminal(str(self.name), Flags(**ctx.find_root().params))
        ctx.obj = ui
        with ui.run():
            if ui.flags.ask_password:
                key = "input_password" if self.name == "encrypt" else "password"
                if key not in ctx.params or ctx.params[key] is not None:
                    raise PDFNixError("Use --ask-password with a PDF input and no input password.")
                if ui.flags.json_output:
                    raise PDFNixError("--ask-password requires an interactive run without --json.")
                ctx.params[key] = typer.prompt("Input password", hide_input=True, err=True)
            return super().invoke(ctx)


InputPdf = Annotated[Path, typer.Argument(help="Input PDF.")]
Output = Annotated[Path, typer.Option("--output", "-o", help="Destination PDF.")]
OutDir = Annotated[Path, typer.Option("--out-dir", "-o", help="Output directory.")]
Pages = Annotated[
    str, typer.Option("--pages", help="Select pages, e.g. '1-3,7,9-', 'odd', 'last' or 'all'.")
]
Password = Annotated[str | None, typer.Option("--password", "-p", help="Input PDF password.")]
Template = Annotated[
    str | None,
    typer.Option(
        "--output-template", help="Filename with {stem}, {page}, {start}, {end} and {ext}."
    ),
]
Dpi = Annotated[int | None, typer.Option("--dpi", min=36, max=1200, help="Resolution in DPI.")]
