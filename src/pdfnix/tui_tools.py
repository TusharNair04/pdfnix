"""Form definitions and in-process execution shared with the Typer commands."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

import typer
from typer.core import TyperOption
from typer.main import get_command

from .bindings import LocalCommand
from .errors import PDFNixError
from .terminal import Flags, Terminal

# Parameters that the CLI validates after parsing can still offer choices in the UI.
_CHOICES = {
    "degrees": ("90", "180", "270"),
    "mode": ("both", "text", "visual"),
    "operation": ("info", "check", "compress", "optimize", "to-text", "rotate", "reverse"),
    "preset": ("balanced", "lossless", "print", "email", "maximum"),
    "position": (
        "center",
        "top-left",
        "top-center",
        "top-right",
        "middle-left",
        "middle-right",
        "bottom-left",
        "bottom-center",
        "bottom-right",
    ),
}
_LABELS = {
    "input_pdf": "Input PDF",
    "inputs": "Input files",
    "additional": "Insert PDF",
    "replacement": "Replacement PDF",
    "out_dir": "Output folder",
    "output": "Output file",
    "user_password": "New password",
    "fmt": "Format",
    "dpi": "DPI",
    "first": "First PDF",
    "second": "Second PDF",
    "fit": "Keep proportions",
}
_HINTS = {
    "output": "Relative paths start in the launch folder. Ctrl+O picks a destination folder.",
    "out_dir": "Type a new folder name or use Ctrl+O to browse existing folders.",
    "pages": "Try 1-3,7, odd, even, last or all. Use ! to exclude pages.",
    "source": "Search a single PDF or select a folder.",
    "inputs": "Mark files with Space in the desired order. Ctrl+E adds a path manually.",
    "key": "For example rendering.dpi, general.color or split.every.",
    "force": "Allow replacing existing outputs for this run. Input files remain protected.",
    "password": "Leave blank for an unprotected input. Passwords stay in this session.",
}


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    help: str
    option: str = ""
    default: str = ""
    choices: tuple[str, ...] = ()
    required: bool = False
    path: bool = False
    negative: str = ""

    @property
    def secret(self) -> bool:
        return "password" in self.name

    @property
    def destination(self) -> bool:
        return self.name in {"out_dir", "output"}


def tools(app: typer.Typer) -> list[LocalCommand]:
    root: Any = get_command(app)
    return sorted(
        (c for c in root.commands.values() if isinstance(c, LocalCommand) and c.name != "tui"),
        key=lambda c: (
            c.rich_help_panel != "Inspection",
            c.rich_help_panel,
            c.name != "info",
            c.name,
        ),
    )


def _field(command: str, param: Any) -> Field:
    name = param.name
    # Typer now describes a variadic argument as list[Path]. Older versions
    # expose only the element type on the parameter.
    descriptor = getattr(param, "type_descriptor", None)
    if descriptor is not None:
        is_path = descriptor.is_path or Path in get_args(descriptor.annotation)
        values = descriptor.choices or ()
    else:
        is_path = param.type.name == "path"
        values = getattr(param.type, "choices", ())
    choices = tuple(str(value) for value in values) or _CHOICES.get(name, ())
    default = str(param.default) if param.default is not None else ""
    if getattr(param, "is_bool_flag", False):
        choices = ("Off", "On")
        default = choices[1] if param.default else choices[0]
    elif name == "fmt" and command == "to-images":
        choices = ("", "png", "jpg")
    elif name == "fmt" and command == "search":
        choices = ("text", "pages")
    elif not default and choices:
        default = choices[0]
    required = param.required or (command, name) in {
        ("encrypt", "user_password"),
        ("decrypt", "password"),
    }
    return Field(
        name,
        _LABELS.get(name, name.replace("_", " ").capitalize()),
        _HINTS.get(name) or param.help or f"Enter {name.replace('_', ' ')}.",
        option=param.opts[0] if isinstance(param, TyperOption) else "",
        default=default,
        choices=choices,
        required=required,
        path=is_path,
        negative=param.secondary_opts[0] if param.secondary_opts else "",
    )


class Form:
    """Derive options and defaults from the installed CLI, preserving CLI validation."""

    def __init__(self, tool: LocalCommand, source: Path | None, flags: Flags):
        self.tool = tool
        self.name = str(tool.name)
        self.flags = flags
        self.fields = [_field(self.name, p) for p in tool.params if p.expose_value]
        self.fields.append(
            Field(
                "force", "Replace existing", _HINTS["force"], choices=("Off", "On"), default="Off"
            )
        )
        self.values = {f.name: f.default for f in self.fields}
        self.values["force"] = "On" if flags.force else "Off"
        self.inputs: list[str] = []
        if source is None:
            return
        if source.is_dir():
            for key in ("source", "folder"):
                if key in self.values:
                    self.values[key] = str(source)
        elif self.name == "batch":
            self.values["folder"] = str(source.parent)
        elif "inputs" in self.values:
            if (self.name == "merge") == (source.suffix.lower() == ".pdf"):
                self.inputs.append(str(source))
        elif source.suffix.lower() == ".pdf":
            for key in ("input_pdf", "first", "source"):
                if key in self.values:
                    self.values[key] = str(source)

    @property
    def writes(self) -> bool:
        if self.name == "config":
            return self.values["action"] in {"init", "reset", "set"}
        if self.name == "metadata":
            return self.values["action"] != "show"
        if self.name == "batch":
            return self.values["operation"] not in {"info", "check"}
        if self.name == "to-text":
            return bool(self.values["output"])
        return "output" in self.values or "out_dir" in self.values

    def visible(self) -> list[Field]:
        hidden = set()
        if not self.writes or self.name == "config":
            hidden.add("force")
        if self.name == "metadata":
            if not self.writes:
                hidden.add("output")
            if self.values["action"] != "set":
                hidden.update({"title", "author", "subject", "keywords", "creator", "producer"})
        if self.name == "config" and self.values["action"] != "set":
            hidden.update({"key", "value"})
        if self.name == "batch":
            operation = self.values["operation"]
            if not self.writes:
                hidden.update({"out_dir", "skip_existing"})
            if operation != "compress":
                hidden.add("preset")
            if operation != "rotate":
                hidden.add("degrees")
                if operation != "to-text":
                    hidden.add("pages")
        return [f for f in self.fields if f.name not in hidden]

    def display(self, field: Field) -> str:
        value = self.values[field.name]
        if field.name == "inputs":
            return " + ".join(Path(item).name for item in self.inputs)
        if value and field.secret:
            return "••••••••"
        return value

    def arguments(self) -> list[str]:
        args: list[str] = []
        positional: list[str] = []
        for field in self.visible():
            if field.name == "force":
                continue
            if field.name == "inputs":
                if not self.inputs:
                    raise PDFNixError("Select input files first.")
                positional.extend(self.inputs)
                continue
            value = self.values[field.name]
            if not value:
                if field.required:
                    raise PDFNixError(f"{field.label} is required.")
                continue
            if not field.option:
                positional.append(value)
            elif field.choices == ("Off", "On"):
                if value == "On":
                    args.append(field.option)
                elif field.negative:
                    args.append(field.negative)
            else:
                args.append(f"{field.option}={value}")
        # Positional values, including search phrases, can begin with a dash.
        return [*args, "--", *positional]

    def execute(
        self, preview: bool, progress: Callable[[int, int], None] | None = None
    ) -> dict[str, Any]:
        """Run the actual command in memory. No shell, process arguments or stdout capture."""
        record: dict[str, Any] = {}
        flags = Flags(
            json_output=True,
            config_file=self.flags.config_file,
            dry_run=preview or self.flags.dry_run,
            force=self.writes and self.values["force"] == "On",
        )
        ui = Terminal(self.name, flags, report=record.update, progress=progress)
        try:
            with self.tool.make_context(self.name, self.arguments(), obj=ui) as ctx:
                self.tool.invoke(ctx)
        except typer.Exit as exc:
            if not record:
                raise PDFNixError("The operation stopped without a result.") from exc
        except typer.TyperException as exc:
            raise PDFNixError(exc.format_message()) from exc
        return record


def _details(data: dict[str, Any], indent: str = "") -> Iterator[str]:
    for key, value in data.items():
        label = {"pdf_version": "PDF version", "size_bytes": "Size in bytes"}.get(
            key, key.replace("_", " ").capitalize()
        )
        if isinstance(value, dict):
            if value:
                yield f"{indent}{label}"
                yield from _details(value, indent + "  ")
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield from _details(item, indent)
                    yield ""
                else:
                    yield f"{indent}{label}   {item}"
        elif value is not None:
            yield f"{indent}{label}   {value}"
        elif indent:
            yield f"{indent}{label}   Unavailable"


def result_lines(data: dict[str, Any], fmt: str | None = None) -> Iterator[str]:
    """Turn the structured CLI response into a readable, scrollable report."""
    if data.get("error"):
        yield data["error"]
        return
    name = data["command"]
    if name == "to-text" and "pages" in data:
        for page in data["pages"]:
            yield f"Page {page['page']}"
            yield page["text"] or "No text on this page."
            yield ""
        return
    if name == "search":
        matches = data["matches"]
        if fmt == "pages":
            yield ", ".join(str(match["page"]) for match in matches) or "No matching pages."
            return
        yield f"{len(matches)} matching {'page' if len(matches) == 1 else 'pages'}"
        for hit in matches:
            yield f"{hit['file']}  ·  page {hit['page']}  ·  {hit['count']} hit(s)"
            yield hit["excerpt"]
            yield ""
        return
    if "outputs" in data and (name != "batch" or data["outputs"]):
        count = len(data["outputs"])
        yield f"{count} output {'file' if count == 1 else 'files'}"
        for output in data["outputs"]:
            action = "Created"
            if data["dry_run"]:
                action = "Replace" if Path(output).exists() else "Create"
            yield f"{action}   {output}"
        if name == "batch":
            yield f"Skipped   {sum(row['skipped'] for row in data['results'])}"
            return
    if name == "metadata" and data.get("metadata") == {}:
        yield "No document metadata found."
    if name == "config" and data["action"] in {"set", "init", "reset"} and data["dry_run"]:
        yield f"Review configuration changes before saving to {data['path']}."
    skip = {"ok", "dry_run", "command", "outputs"}
    yield from _details({k: v for k, v in data.items() if k not in skip})
